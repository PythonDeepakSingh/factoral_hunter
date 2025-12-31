import os
import sys
import django
import asyncio
import json
import time
from datetime import datetime
import redis.asyncio as redis 

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from general_hq.models import DhanCredential
from dhanhq import dhanhq

# --- SAFETY CONFIG ---
REDIS_HOST = 'localhost'
REDIS_PORT = 6379
PAPER_MODE = True  # <--- YAHAN CHANGE KAREIN FOR REAL TRADE (True = Demo, False = Real)

def log(msg):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

def get_dhan_client():
    creds = DhanCredential.objects.first()
    if creds: return dhanhq(creds.client_id, creds.access_token)
    return None

class AsyncSniper:
    def __init__(self):
        self.redis = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=0)
        self.dhan = get_dhan_client()
        self.cached_balance = 5000.0

    async def update_wallet_balance(self):
        try:
            if not PAPER_MODE and self.dhan:
                funds = await asyncio.to_thread(self.dhan.get_fund_limits)
                if 'data' in funds:
                    self.cached_balance = float(funds['data'].get('availabelToTradeBalance', 5000.0))
            # Paper mode mein hum assume karte hain balance wahi hai
            await self.redis.set("system:live_balance", self.cached_balance)
        except: pass

    def get_dynamic_quantity(self, symbol):
        balance = self.cached_balance
        sym = symbol.upper()

        # AUDIT FIX: USDINR Margin is ~2k. 
        # 5k Capital pe 2 lots (4k margin) is 80% usage -> TOO RISKY.
        # Safe Limit: 1 Lot max until capital > 8k.
        if "USDINR" in sym:
            return 1 if balance < 8000 else int(balance / 3000)

        if "EURINR" in sym or "JPYINR" in sym:
            return 1

        if "TATA" in sym or "ITC" in sym:
            return 5 # Small quantity for equity

        if "GOLD" in sym: return 0 
            
        return 1

    async def check_pnl_lock(self):
        try:
            target_pct_raw = await self.redis.get("system:target_pct")
            target_pct = float(target_pct_raw) if target_pct_raw else 5.0
            daily_target_inr = (self.cached_balance * target_pct) / 100
            daily_loss_limit = -1 * (self.cached_balance * 0.03) # Max 3% Risk

            current_pnl = float(await self.redis.get("daily_pnl") or 0.0)
            
            if current_pnl >= daily_target_inr:
                log(f"🎉 TARGET HIT (+₹{current_pnl}). Stopping.")
                await self.redis.set("system:status", "RED")
                return False
            
            if current_pnl <= daily_loss_limit:
                log(f"🛑 LOSS LIMIT HIT (₹{current_pnl}). Stopping.")
                await self.redis.set("system:status", "RED")
                return False
            return True
        except: return True

    async def place_order(self, action, symbol, sec_id, segment, stop_loss):
        status = await self.redis.get("system:status")
        if status and status.decode('utf-8') != "GREEN": return
        if not await self.check_pnl_lock(): return

        await self.update_wallet_balance()
        qty = self.get_dynamic_quantity(symbol)
        if qty == 0: return

        # --- EXECUTION ---
        order_msg = f"{action} {symbol} | Qty: {qty} | SL: {stop_loss:.2f}"
        
        if PAPER_MODE:
            log(f"📝 [PAPER] {order_msg}")
            # Simulate Success in Redis
            pos_val = 1 if action == "BUY" else -1
            if action == "EXIT": pos_val = 0
            await self.redis.hset("portfolio", symbol, pos_val)
        else:
            # REAL TRADE
            log(f"🚀 [REAL] {order_msg}")
            # ... Real API Code ...
            try:
                # self.dhan.place_order(...) -> Uncomment for Real
                pass
            except Exception as e: log(f"Order Error: {e}")

    async def run(self):
        await self.redis.set("system:status", "GREEN")
        mode = "PAPER TRADING (Safe)" if PAPER_MODE else "REAL MONEY (Risky)"
        log(f"🎯 Sniper Active in {mode} Mode.")
        
        pubsub = self.redis.pubsub()
        await pubsub.subscribe('strategy_updates')

        async for message in pubsub.listen():
            if message['type'] == 'message':
                try:
                    data = json.loads(message['data'])
                    symbol = data.get('pair')
                    sec_id = data.get('security_id')
                    segment = data.get('segment')
                    sl = data.get('stop_loss', 0)
                    bias = data.get('bias')

                    action = "BUY" if bias == "BULLISH" else "SELL"
                    await self.place_order(action, symbol, sec_id, segment, sl)

                except Exception as e: log(f"Error: {e}")

if __name__ == "__main__":
    try:
        import uvloop
        asyncio.set_event_loop_policy(uvloop.EventLoopPolicy())
    except: pass
    sniper = AsyncSniper()
    asyncio.run(sniper.run())