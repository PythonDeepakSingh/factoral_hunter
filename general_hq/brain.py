import os
import sys
import django
import asyncio
import pandas as pd
import pandas_ta as ta
import numpy as np
import json
import redis.asyncio as redis  # Async Redis
from datetime import datetime, timedelta, time as dtime
from groq import AsyncGroq      # Async AI
from django.db import close_old_connections
from concurrent.futures import ThreadPoolExecutor # For Math

# --- DJANGO SETUP ---
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from general_hq.models import DhanCredential, TradingPair, DailyStrategy
from dhanhq import dhanhq

# --- CONFIG ---
REDIS_HOST = 'localhost'
REDIS_PORT = 6379
GROQ_API_KEY = "gsk_HY..." # <--- APNI REAL GROQ KEY YAHAN PASTE KAREIN

class FractalHunterEngine:
    def __init__(self):
        self.redis = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=0)
        self.groq_client = AsyncGroq(api_key=GROQ_API_KEY)
        self.dhan = self._get_dhan_client_sync()
        # Thread Pool for CPU heavy tasks (Math/Resampling)
        self.executor = ThreadPoolExecutor(max_workers=4)
        print("🚀 Fractal Hunter v5.1 (Smart Manager) Initialized")

    def _get_dhan_client_sync(self):
        creds = DhanCredential.objects.first()
        if creds: return dhanhq(creds.client_id, creds.access_token)
        return None

    # ---------------------------------------------------------
    # 1. CPU-BOUND TASKS (Maths - Run in Thread)
    # ---------------------------------------------------------
    def _cpu_calculate_yang_zhang(self, df, window=30):
        try:
            # Numerical Sanitization
            def safe_log(numerator, denominator):
                with np.errstate(divide='ignore', invalid='ignore'):
                    res = np.log(numerator / denominator.replace(0, np.nan))
                return res

            log_ho = safe_log(df['High'], df['Open'])
            log_lo = safe_log(df['Low'], df['Open'])
            log_co = safe_log(df['Close'], df['Open'])
            log_oc = safe_log(df['Open'], df['Close'].shift(1))
            
            n = window
            den = 1.34 + (n + 1) / (n - 1)
            k = 0.34 / den

            var_oj = log_oc.rolling(window).var()
            var_oc = (df['Open'] / df['Close']).apply(np.log).rolling(window).var()
            rs_var = (log_ho * (log_ho - log_co)) + (log_lo * (log_lo - log_co))
            var_rs = rs_var.rolling(window).mean()

            yz_var = var_oj + (k * var_oc) + ((1 - k) * var_rs)
            
            return (np.sqrt(yz_var) * df['Close']).fillna(0)

        except Exception as e:
            # Fallback to ATR if math fails
            return df.ta.atr(length=14).fillna(0)

    def _cpu_robust_resample(self, raw_df, timeframe):
        tf_map = {'1min': '1min', '3min': '3min', '5min': '5min', '15min': '15min', '30min': '30min'}
        rule = tf_map.get(timeframe, '15min')
        
        ohlc = {
            'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'
        }
        
        # label='right' ensures we don't peek into the future
        resampled = raw_df.resample(rule, closed='right', label='right').agg(ohlc)
        
        # Fill gaps logic
        resampled['Close'] = resampled['Close'].ffill(limit=3)
        resampled['Open'] = resampled['Open'].fillna(resampled['Close'])
        resampled['High'] = resampled['High'].fillna(resampled['Close'])
        resampled['Low'] = resampled['Low'].fillna(resampled['Close'])
        
        return resampled.dropna()

    # ---------------------------------------------------------
    # 2. ASYNC WRAPPERS
    # ---------------------------------------------------------
    async def get_yang_zhang_vol(self, df):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, self._cpu_calculate_yang_zhang, df)

    async def get_resampled_data(self, df, tf):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, self._cpu_robust_resample, df, tf)

    # ---------------------------------------------------------
    # 3. CORE TRADING LOGIC
    # ---------------------------------------------------------
    async def process_pair(self, strategy):
        # NOTE: Hum yahan 'DailyStrategy' object le rahe hain, sirf Pair nahi.
        pair = strategy.pair
        
        # A. FILTER: Check Bias
        if strategy.market_bias == 'NO_TRADE':
            # print(f"Skipping {pair.symbol} (Bias: NO TRADE)")
            return

        # B. Fetch Data (Network I/O)
        try:
            # Threading for sync API call
            raw_data = await asyncio.to_thread(
                self.dhan.historical_minute_charts,
                symbol=pair.symbol,
                exchange_segment=pair.exchange_segment,
                instrument_type='FUT',
                expiry_code=0,
                from_date=(datetime.now() - timedelta(days=5)).strftime('%Y-%m-%d'),
                to_date=datetime.now().strftime('%Y-%m-%d')
            )
        except Exception as e:
            print(f"Data Error {pair.symbol}: {e}")
            return

        if 'data' not in raw_data: return

        # C. Dataframe Prep
        df = pd.DataFrame(raw_data['data'])
        df = df.rename(columns={'start_Time': 'datetime', 'high': 'High', 'low': 'Low', 'close': 'Close', 'open': 'Open', 'volume': 'Volume'})
        if 'datetime_k' in df: df['datetime'] = df['datetime_k']
        df['datetime'] = pd.to_datetime(df['datetime'])
        df.set_index('datetime', inplace=True)

        # D. Timeframe Selection (AI vs Default)
        # Agar aaj AI ne koi timeframe diya hai to wo use karo, warna Default.
        active_tf = strategy.today_timeframe if strategy.today_timeframe else pair.default_timeframe
        
        # E. Resample & Indicators
        df_tf = await self.get_resampled_data(df, active_tf)
        df_tf['YZ_VOL'] = await self.get_yang_zhang_vol(df_tf)
        df_tf['RSI'] = df_tf.ta.rsi(length=14)
        df_tf['ADX'] = df_tf.ta.adx(length=14)['ADX_14']

        # F. Signal Logic
        last = df_tf.iloc[-1]
        prev = df_tf.iloc[-2]
        
        # Dynamic Stop Loss
        vol_stop = last['YZ_VOL'] * 2.0 
        min_floor = pair.min_atr
        final_stop_dist = max(vol_stop, min_floor)

        signal = None
        stop_loss = 0.0

        # AI Bias Filter
        # Agar AI Bullish hai -> Sirf Buy Signal dhundo.
        # Agar AI Bearish hai -> Sirf Sell Signal dhundo.
        # Agar Neutral hai -> Dono chalega.
        allow_buy = strategy.market_bias in ['BULLISH', 'NEUTRAL']
        allow_sell = strategy.market_bias in ['BEARISH', 'NEUTRAL']

        # 1. TREND STRATEGY
        if pair.strategy_type == 'TREND':
            if last['ADX'] > pair.adx_threshold:
                # Breakout Check
                is_breakout = prev['High'] > df_tf.iloc[-3]['High']
                is_breakdown = prev['Low'] < df_tf.iloc[-3]['Low']
                
                if is_breakout and allow_buy: 
                    signal = "BUY"
                    stop_loss = last['Close'] - final_stop_dist
                elif is_breakdown and allow_sell:
                    signal = "SELL"
                    stop_loss = last['Close'] + final_stop_dist

        # 2. MEAN REVERSION STRATEGY
        elif pair.strategy_type == 'MEAN_REV':
            if last['RSI'] < 30 and allow_buy: 
                signal = "BUY"
                stop_loss = last['Close'] - final_stop_dist
            elif last['RSI'] > 70 and allow_sell: 
                signal = "SELL"
                stop_loss = last['Close'] + final_stop_dist

        # G. Broadcast Signal
        if signal:
            print(f"⚡ SIGNAL: {pair.symbol} [{active_tf}] -> {signal} @ {last['Close']:.2f}")
            payload = {
                "pair": pair.symbol,
                "security_id": pair.dhan_security_id,
                "segment": pair.exchange_segment,
                "bias": "BULLISH" if signal == "BUY" else "BEARISH", # Sniper samjhega
                "price": last['Close'],
                "stop_loss": stop_loss
            }
            # Redis Publish
            await self.redis.publish('strategy_updates', json.dumps(payload))

    # ---------------------------------------------------------
    # 4. MAIN LOOP (The Manager)
    # ---------------------------------------------------------
    async def main_loop(self):
        print("🧠 Async Brain v5.1 Active. Waiting for proper time...")
        
        while True:
            try:
                # --- A. TIME CHECK (Auto-Sleep) ---
                current_now = datetime.now()
                current_time = current_now.time()
                
                # 1. Weekend Check (Sat/Sun ko mat chalo)
                if current_now.weekday() >= 5:
                    print(f"zzz... Weekend ({current_now.strftime('%A')}). Sleeping 1 hour.")
                    await asyncio.sleep(3600)
                    continue

                # 2. Market Hours Check (09:00 AM to 11:30 PM)
                market_open = dtime(9, 0)
                market_close = dtime(23, 30)
                
                if not (market_open <= current_time <= market_close):
                    print(f"zzz... Market Closed ({current_time.strftime('%H:%M')}). Waiting for 09:00 AM.")
                    await asyncio.sleep(300) # 5 Min Sleep
                    continue

                # --- B. FETCH "TODAY'S" STRATEGIES ONLY ---
                # Connection refresh zaroori hai loop mein
                close_old_connections()
                
                # Logic: Sirf wahi pairs uthao jinki 'Date = Aaj' ki strategy database mein hai.
                # "No News = No Trade" Rule yahan apply hota hai.
                today_strategies = await asyncio.to_thread(
                    lambda: list(DailyStrategy.objects.filter(date=current_now.date()))
                )

                if not today_strategies:
                    print("⚠️ No Active Strategies Found for Today! (No News = No Trade)")
                    print("-> Please Admin Panel mein jakar aaj ki Strategy banayein.")
                    await asyncio.sleep(60) # 1 min wait karke fir check karo
                    continue

                # --- C. RUN PROCESS ---
                # Saare valid pairs ko ek saath process karo (Concurrency)
                tasks = [self.process_pair(strat) for strat in today_strategies]
                await asyncio.gather(*tasks)

                # Loop Delay (CPU bachane ke liye)
                await asyncio.sleep(1)

            except Exception as e:
                print(f"❌ Loop Error: {e}")
                await asyncio.sleep(5)

if __name__ == "__main__":
    engine = FractalHunterEngine()
    try:
        asyncio.run(engine.main_loop())
    except KeyboardInterrupt:
        print("🛑 Brain Stopped by User.")