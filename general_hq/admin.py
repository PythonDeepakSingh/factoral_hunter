from django.contrib import admin
from django.utils.html import format_html
from .models import DailyStrategy, TradingPair, ResearchPrompt, DhanCredential 

@admin.register(DhanCredential)
class DhanCredentialAdmin(admin.ModelAdmin):
    list_display = ('client_id', 'updated_at')
    # Sirf ek hi API key allow karne ke liye logic
    def has_add_permission(self, request):
        return not DhanCredential.objects.exists()

@admin.register(ResearchPrompt)
class ResearchPromptAdmin(admin.ModelAdmin):
    list_display = ('title', 'is_active')

@admin.register(TradingPair)
class TradingPairAdmin(admin.ModelAdmin):
    # Important settings list mein dikhengi
    list_display = ('symbol', 'default_timeframe', 'strategy_type', 'min_atr', 'is_active')
    list_editable = ('is_active', 'strategy_type') # Bahar se hi change kar sakte hain
    
    # Detail View ka structure
    fieldsets = (
        ('Basic Info', {'fields': ('symbol', 'is_active')}),
        ('Dhan Settings', {'fields': ('dhan_security_id', 'exchange_segment')}),
        ('Strategy Config', {'fields': ('default_timeframe', 'strategy_type', 'min_atr', 'adx_threshold')}),
    )

@admin.register(DailyStrategy)
class DailyStrategyAdmin(admin.ModelAdmin):
    # Aaj ka Plan yahan dikhega
    list_display = ('date', 'pair', 'market_bias', 'target_percentage', 'today_timeframe', 'risk_mode')
    date_hierarchy = 'date' # Date wise filter
    list_filter = ('pair', 'market_bias', 'risk_mode')
    
    # Target % ko highlight karne ke liye (Optional Decorator)
    def target_display(self, obj):
        return f"{obj.target_percentage}%"
    target_display.short_description = 'Profit Target'