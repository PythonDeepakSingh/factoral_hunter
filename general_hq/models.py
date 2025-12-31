from django.db import models
from django.utils import timezone
from .ai_brain import analyze_market_data 
import redis
import json

class ResearchPrompt(models.Model):
    title = models.CharField(max_length=100, default="Master Research Prompt")
    template = models.TextField(help_text="Use {PAIR} as a placeholder.")
    is_active = models.BooleanField(default=True)
    def __str__(self): return self.title

# ==========================================
# 1. TRADING PAIR (Universal Settings)
# ==========================================
class TradingPair(models.Model):
    symbol = models.CharField(max_length=20, unique=True)
    dhan_security_id = models.CharField(max_length=10, default="1334", help_text="Dhan ID")
    exchange_segment = models.CharField(max_length=10, default="NSE_CD", help_text="NSE_CD, NSE_FNO")
    is_active = models.BooleanField(default=True)
    
    # --- UNIVERSAL DEFAULT ---
    TIMEFRAME_CHOICES = [
        ('1min', '1 Minute (Aggressive)'),
        ('3min', '3 Minutes (Scalping)'),
        ('5min', '5 Minutes (Intraday Gold/Crude)'),
        ('15min', '15 Minutes (Nifty Trend)'),
        ('30min', '30 Minutes (Safe Mode)'),
        ('60min', '1 Hour (Swing Trading)'),
    ]
    default_timeframe = models.CharField(max_length=10, choices=TIMEFRAME_CHOICES, default='15min', help_text="Universal Setting")
    
    # Strategy Config
    STRATEGY_CHOICES = [('TREND', 'Trend Following'), ('MEAN_REV', 'Mean Reversion')]
    strategy_type = models.CharField(max_length=10, choices=STRATEGY_CHOICES, default='TREND')
    
    # --- NEW FIELDS FOR BRAIN V3.0 (Ye Missing The) ---
    min_atr = models.FloatField(default=0.0, help_text="Minimum Stop Loss gap (USDINR)")
    adx_threshold = models.IntegerField(default=20, help_text="Min ADX Strength (Gold/Crude)")
    
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self): return self.symbol

    def get_todays_prompt(self):
        master = ResearchPrompt.objects.filter(is_active=True).first()
        if master: return master.template.replace("{PAIR}", self.symbol)
        return "Error: Create Master Prompt first."

# ==========================================
# 2. DAILY STRATEGY MODEL (Aaj ka Plan)
# ==========================================
class DailyStrategy(models.Model):
    BIAS_CHOICES = [('BULLISH', 'Bullish'), ('BEARISH', 'Bearish'), ('NEUTRAL', 'Neutral'), ('NO_TRADE', 'No Trade')]
    RISK_CHOICES = [('LOW', 'Low'), ('MEDIUM', 'Medium'), ('HIGH', 'High')]

    pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='strategies')
    date = models.DateField(default=timezone.now)
    
    market_bias = models.CharField(max_length=10, choices=BIAS_CHOICES, default='NEUTRAL')
    risk_mode = models.CharField(max_length=10, choices=RISK_CHOICES, default='MEDIUM')
    target_percentage = models.FloatField(default=5.0, help_text="AI Suggested Target %")
    
    # --- AAJ KA FINAL TIMEFRAME (Fix: Default overwrite nahi hoga) ---
    today_timeframe = models.CharField(max_length=10, blank=True, help_text="AI Override Timeframe (Aaj ke liye)")
    
    news_block_start = models.TimeField(null=True, blank=True)
    news_block_end = models.TimeField(null=True, blank=True)
    ai_analysis = models.TextField(blank=True, help_text="English News paste karein")
    
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('date', 'pair')
        verbose_name = "Daily Strategy"
        verbose_name_plural = "Daily Strategies"

    def __str__(self): return f"{self.date} - {self.pair.symbol}"

    def save(self, *args, **kwargs):
        # AI Processing Logic
        if self.ai_analysis and (not self.pk or not self.today_timeframe):
            # Sirf tab call karo jab naya ho ya AI field khali ho
            print(f"🤖 AI Analyzing {self.pair.symbol}...")
            
            # --- FIX 1: Pass 3 Arguments (Default Timeframe bhi bhejo) ---
            ai_result = analyze_market_data(self.pair.symbol, self.ai_analysis, self.pair.default_timeframe)

            if ai_result:
                self.market_bias = ai_result.get('market_bias', 'NEUTRAL')
                self.risk_mode = ai_result.get('risk_mode', 'MEDIUM')
                # AI se % uthao (Agar AI ne suggest kiya hai)
                self.target_percentage = float(ai_result.get('suggested_profit_pct', 5.0))
                
                # --- FIX 2: Check Correct Key & Don't Overwrite Default ---
                suggested = ai_result.get('suggested_timeframe')
                if suggested:
                    print(f"🔄 AI Suggested: {suggested} (Default: {self.pair.default_timeframe})")
                    self.today_timeframe = suggested # Sirf aaj ke variable mein save karo
                else:
                    self.today_timeframe = self.pair.default_timeframe
        
        # Fallback: Agar AI fail ho jaye, to default use karo
        if not self.today_timeframe:
             self.today_timeframe = self.pair.default_timeframe

        super().save(*args, **kwargs)

        # Redis Broadcast
        try:
            r = redis.Redis(host='localhost', port=6379, db=0)
            
            # Hum ab yahan Rupees calculate nahi karenge.
            # Sirf Percentage bhejenge. Sniper live balance se calculate karega.
            r.set("system:target_pct", self.target_percentage)
            
            payload = {
                "pair": self.pair.symbol,
                "timeframe": self.today_timeframe, # Brain ab ye padhega
                "bias": self.market_bias,
                "target_pct": self.target_percentage # New Field for Sniper
            }
            r.publish('strategy_updates', json.dumps(payload))
            print(f"✅ Strategy Updated: Target {self.target_percentage}% (Sent to Redis)")
        except: pass

class DhanCredential(models.Model):
    client_id = models.CharField(max_length=50)
    access_token = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)
    def save(self, *args, **kwargs):
        if not self.pk and DhanCredential.objects.exists():
            self.pk = DhanCredential.objects.first().pk
        super().save(*args, **kwargs)