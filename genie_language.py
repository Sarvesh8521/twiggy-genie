"""Hindi and Hinglish normalization/localization helpers for Genie."""

from __future__ import annotations

import re


def _hindi_planner_text(text: str) -> str:
    """Normalize common Hindi and Romanized Hinglish food-order phrases for the deterministic planner."""
    replacements = [
        (r"कम\s+मसालेदार|कम\s+मसाला|kam\s+teekha|kam\s+tikha|kam\s+spicy", "less spicy"),
        (r"ज़्यादा\s+तीखा|तीखा|teekha|tikha", "spicy"),
        (r"बिरयानी|biryani", "biryani"), (r"चिकन|chicken", "chicken"),
        (r"पनीर|paneer", "paneer"), (r"जैन|jain", "jain"),
        (r"शाकाहारी|वेज|shakahari|vegetarian", "vegetarian"),
        (r"चीनी|chinese", "chinese"), (r"मूंगफली|moongfali|mungfali", "peanuts"),
        (r"दूध|डेयरी|doodh", "dairy"), (r"अंडा|अंडे|\banda\b|\bande\b", "egg"),
        (r"बिना|bina", "without"),
        (r"ऑर्डर\s+करो|ऑर्डर\s+करना\s+है|मंगाओ|मंगा\s+दो|order\s+karo|manga\s+do", "order"),
        (r"मुझे|मेरे\s+लिए|चाहिए|कृपया|खाना|खाने\s+के\s+लिए|mere\s+liye|mujhe|chahiye", " "),
        (r"mat\s+daalna|mat\s+dena|nahi\s+chahiye|nahin\s+chahiye|nahi\s+dalna|nahin\s+dalna", "no"),
        (r"ke\s+andar|ke\s+niche|ke\s+neeche|se\s+kam|tak", "under"),
    ]
    value = text
    for pattern, replacement in replacements:
        value = re.sub(pattern, replacement, value, flags=re.I)
    # Hindi commonly puts the budget after the amount: "300 ke andar".
    value = re.sub(r"\b(\d{2,5})\s+under\b", r"under \1", value, flags=re.I)
    # Convert post-positioned Hindi time: "30 min mein" / "30 minute me".
    value = re.sub(
        r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\s+(?:mein|me)\b",
        r"within \1 minutes", value, flags=re.I,
    )
    value = re.sub(r"\bdo\s+(paneer|chicken|veg|egg|dosa|biryani|rice)\b", r"2 \1", value, flags=re.I)
    return " ".join(value.split())


def _hindi_reply(text: str) -> str:
    # Keep catalog names and rupee amounts intact while localizing the common fallback prompts.
    exact = {
        "Your cart is empty. Tell me what you’d like and I’ll find a safe option.": "आपका कार्ट खाली है। बताइए आप क्या खाना चाहेंगे, मैं सुरक्षित विकल्प ढूँढूँगा।",
        "What dish or cuisine should I look for, and do you have a budget in mind?": "आप कौन सा व्यंजन या cuisine चाहते हैं? क्या कोई बजट है?",
        "No order was placed. Your cart is still saved; tell me what you’d like to change.": "कोई ऑर्डर नहीं दिया गया। आपका कार्ट सुरक्षित है; बताइए क्या बदलना है।",
    }
    if text in exact:
        return exact[text]
    if text.startswith("Spend acknowledged for ₹"):
        amount = re.search(r"₹(\d+)", text)
        total = amount.group(1) if amount else ""
        return f"₹{total} के खर्च की पुष्टि दर्ज हुई। अभी ऑर्डर नहीं दिया गया है। इसे देने के लिए अलग से एक बार और **हाँ** कहें, या रोकने के लिए **नहीं** कहें।"
    if text.startswith("Placed **"):
        return text.replace("Placed **", "ऑर्डर दिया गया **").replace(" for ₹", " कुल ₹").replace(". Current status:", ". स्थिति:").replace(". I’ll show live updates here.", ". लाइव अपडेट यहीं मिलेंगे।")
    return (text.replace("Cart preview", "ऑर्डर की समीक्षा")
            .replace("Total:", "कुल:").replace("ETA about", "अनुमानित समय")
            .replace("Safety checks:", "सुरक्षा जांच:")
            .replace("Reply **yes** to place it, or tell me what to change.", "ऑर्डर देने के लिए **हाँ** कहें, या बदलाव बताएं।")
            .replace("No order has been placed.", "अभी कोई ऑर्डर नहीं दिया गया है।"))


def _hinglish_reply(text: str) -> str:
    """Readable Roman-Hindi fallbacks; catalog names, ids and amounts remain unchanged."""
    replacements = [
        ("Your cart is empty. Tell me what you’d like and I’ll find a safe option.", "Aapka cart empty hai. Bataiye kya khana hai; main safe option dhoondhunga."),
        ("What dish or cuisine should I look for, and do you have a budget in mind?", "Kaunsi dish ya cuisine chahiye? Koi budget preference hai?"),
        ("Cart preview", "Cart preview"),
        ("Safety checks:", "Safety checks:"),
        ("Reply **yes** to place it, or tell me what to change.", "Order place karne ke liye **yes** boliye, ya bataiye kya change karna hai."),
        ("No order has been placed.", "Abhi order place nahi hua hai."),
        ("No order was placed.", "Order place nahi hua."),
    ]
    value = text
    for source, target in replacements:
        value = value.replace(source, target)
    if value.startswith("Spend acknowledged for ₹"):
        amount = re.search(r"₹(\d+)", value)
        total = amount.group(1) if amount else ""
        return f"₹{total} spend acknowledge ho gaya. Abhi order place nahi hua. Place karne ke liye alag se ek baar aur **yes** boliye, ya **no** bolkar cancel kijiye."
    if value.startswith("Placed **"):
        value = value.replace("Placed **", "Order **").replace(" for ₹", " ₹").replace(". Current status:", ". Current status:")
        value += " Live updates yahin milenge."
    return value
