import os
from groq import Groq
import json
import re

# --- CONFIG ---
# Apni Real API Key Yahan Dalein
API_KEY = "gsk_HY..." 

def analyze_market_data(pair, raw_research, default_tf):
    print(f"🧠 AI Brain processing {pair} (Default: {default_tf})...")

    try:
        client = Groq(api_key=API_KEY)
        
        system_instruction = """
        You are a Senior Algo-Trading Risk Manager.
        
        INPUTS:
        1. Trading Pair
        2. Today's News/Research
        3. Default Timeframe

        YOUR TASK:
        Analyze the Volatility profile based on the news.
        
        1. TIME SELECTION:
        - High Volatility/News Event -> Suggest LOWER Timeframe (e.g., 5min).
        - Choppy/Sideways -> Suggest HIGHER Timeframe (e.g., 30min).
        - Normal -> Keep "Default".

        2. PROFIT TARGET (Crucial):
        - Suggest a safe Daily Profit Target % based on risk.
        - Risky/Choppy Day: Suggest 2.0% to 3.0%.
        - Strong Trend Day: Suggest 5.0% to 10.0%.

        Return ONLY a JSON object:
        {
            "market_bias": "BULLISH" | "BEARISH" | "NEUTRAL" | "NO_TRADE",
            "risk_mode": "LOW" | "MEDIUM" | "HIGH",
            "suggested_timeframe": "5min" | "15min" | "30min",
            "suggested_profit_pct": 5.0, 
            "reason": "Short reason"
        }
        """

        user_message = f"""
        PAIR: {pair}
        DEFAULT TIMEFRAME: {default_tf}
        NEWS: {raw_research}
        """

        chat_completion = client.chat.completions.create(
            messages=[
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": user_message},
            ],
            model="llama-3.3-70b-versatile",
            temperature=0.1,
        )

        response_text = chat_completion.choices[0].message.content
        
        # Cleaning Response
        clean_text = re.sub(r'```json\n|\n```', '', response_text).strip()
        clean_text = clean_text.replace("```", "")
        
        return json.loads(clean_text)

    except Exception as e:
        print(f"❌ AI Error: {e}")
        return None