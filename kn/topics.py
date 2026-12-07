"""Photo topics. Gemini picks one topic key per story; the photo comes from assets/library/<key>/.

Each topic: key -> (description Gemini sees, Openverse search queries used once to build the library,
                    news categories it usually belongs to)
"""

TOPICS = {
    # ---- money / business
    "stock_market":        ("शेयर बाज़ार, सेंसेक्स-निफ्टी, IPO, निवेश", ["stock market", "financial chart", "business graph"], ["business"]),
    "gold_silver":         ("सोना-चांदी के दाम, गहने", ["gold jewellery", "gold bars", "gold coins"], ["business"]),
    "money_rupee":         ("पैसा, सैलरी, बचत, महंगाई, बजट, टैक्स", ["indian rupee", "money coins", "cash notes", "calculator money"], ["business", "yojana"]),
    "digital_payment":     ("UPI, बैंक, ATM, कार्ड, लोन, EMI", ["mobile payment", "credit card", "atm machine", "bank"], ["business", "tech"]),
    "fuel_petrol":         ("पेट्रोल-डीज़ल, गैस सिलेंडर, ऊर्जा के दाम", ["fuel pump petrol", "gas station", "oil refinery"], ["business"]),
    "shopping_market":     ("बाज़ार, ख़रीदारी, ऑफ़र, सेल, ई-कॉमर्स", ["shopping market", "shopping bags", "grocery store"], ["business"]),
    "car_bike_auto":       ("कार, बाइक, ऑटो लॉन्च, गाड़ियों की बिक्री", ["car showroom", "new car", "motorcycle"], ["business", "tech"]),
    "real_estate_home":    ("घर, प्रॉपर्टी, किराया, होम लोन", ["apartment buildings", "house keys", "construction building"], ["business"]),
    "office_jobs":         ("नौकरी, भर्ती, कंपनी, ऑफ़िस, स्टार्टअप", ["office work laptop", "business meeting", "job interview"], ["business", "jobs"]),
    "farming_agriculture": ("खेती, किसान, फसल, मंडी, गांव", ["farmer field", "wheat field", "rice paddy", "tractor farm"], ["business", "india", "yojana"]),

    # ---- sports
    "cricket":             ("क्रिकेट", ["cricket match", "cricket stadium", "cricket ball", "cricket bat"], ["sports"]),
    "football":            ("फ़ुटबॉल", ["football match", "soccer ball", "football stadium"], ["sports"]),
    "badminton_tennis":    ("बैडमिंटन, टेनिस, टेबल टेनिस", ["badminton", "tennis court", "tennis ball"], ["sports"]),
    "athletics_olympics":  ("एथलेटिक्स, ओलंपिक, दौड़, कुश्ती, हॉकी, अन्य खेल", ["running track", "athletics race", "hockey field", "wrestling"], ["sports"]),
    "chess":               ("शतरंज", ["chess board", "chess pieces"], ["sports"]),
    "trophy_win":          ("जीत, ट्रॉफ़ी, मेडल, रिकॉर्ड", ["trophy cup", "medals", "winner podium"], ["sports"]),

    # ---- science / space / nature / health
    "space_rocket":        ("रॉकेट लॉन्च, सैटेलाइट, ISRO, अंतरिक्ष मिशन", ["rocket launch", "satellite space", "space shuttle"], ["science"]),
    "astronomy_sky":       ("तारे, ग्रह, चांद, ग्रहण, उल्का वर्षा", ["night sky stars", "milky way", "moon", "telescope"], ["science"]),
    "science_lab":         ("वैज्ञानिक शोध, खोज, प्रयोगशाला", ["laboratory", "microscope", "science research"], ["science"]),
    "health_medical":      ("स्वास्थ्य, अस्पताल, दवा, डॉक्टर, बीमारी से बचाव", ["hospital corridor", "doctor", "medical equipment", "syringe vaccine"], ["science", "india"]),
    "food_nutrition":      ("खाना, पोषण, फल-सब्ज़ी के दाम, रसोई", ["vegetables market", "indian food", "fruits"], ["science", "business"]),
    "nature_wildlife":     ("जानवर, जंगल, पर्यावरण, पेड़-पौधे", ["tiger", "elephant", "forest trees", "deer", "peacock", "birds flying"], ["science"]),
    "climate_pollution":   ("प्रदूषण, स्मॉग, जलवायु परिवर्तन", ["smog city", "air pollution", "factory smoke"], ["science", "india"]),

    # ---- tech
    "smartphone":          ("मोबाइल फ़ोन, लॉन्च, iPhone, Android", ["mobile phone", "cell phone", "phone screen", "smartphone"], ["tech"]),
    "computer_laptop":     ("लैपटॉप, कंप्यूटर, सॉफ़्टवेयर", ["laptop computer", "computer screen", "typing keyboard", "laptop"], ["tech"]),
    "ai_robot":            ("AI, रोबोट, नई तकनीक", ["robot", "artificial intelligence", "circuit board"], ["tech"]),
    "internet_apps":       ("इंटरनेट, ऐप, सोशल मीडिया, साइबर सुरक्षा, डेटा", ["data center", "server room", "network cables"], ["tech"]),
    "electric_vehicle":    ("इलेक्ट्रिक गाड़ी, चार्जिंग, सोलर", ["electric car charging", "solar panels", "wind turbine"], ["tech", "business"]),

    # ---- India / daily life
    "weather_cold":        ("ठंड, कोहरा, बर्फ़बारी, शीतलहर", ["snow mountain road", "fog winter", "snowfall"], ["india"]),
    "weather_rain":        ("बारिश, मानसून, बाढ़", ["monsoon rain", "rain street", "flood water"], ["india"]),
    "weather_heat":        ("गर्मी, लू, सूखा", ["hot sun", "summer heat", "dry land drought"], ["india"]),
    "train_railway":       ("ट्रेन, रेलवे, वंदे भारत, रेल टिकट", ["train", "railway station platform", "locomotive", "passenger train"], ["india"]),
    "flight_airport":      ("फ़्लाइट, एयरपोर्ट, हवाई यात्रा", ["airplane sky", "airport terminal", "aircraft"], ["india", "business"]),
    "road_traffic":        ("सड़क, हाईवे, ट्रैफ़िक, टोल, जाम", ["highway road", "traffic jam", "toll road"], ["india"]),
    "city_metro":          ("शहर, मेट्रो, बिजली-पानी, नगर सुविधाएं", ["metro train", "city skyline", "street lights"], ["india"]),
    "education_exam":      ("स्कूल, कॉलेज, परीक्षा, रिज़ल्ट, छात्र", ["students classroom", "exam paper", "books study"], ["india", "jobs", "inspiring"]),
    "festival_celebration":("त्योहार, मेला, उत्सव, रोशनी", ["diwali lights", "festival lights", "fireworks"], ["india", "entertainment"]),
    "tourism_monument":    ("पर्यटन, घूमना, ऐतिहासिक इमारतें", ["india gate", "taj mahal", "red fort", "palace india"], ["india"]),
    "government_documents":("सरकारी योजना, दस्तावेज़, आधार/पैन, नियम बदले", ["documents paperwork", "office files", "signing document"], ["india", "business", "yojana", "jobs"]),
    "politics_govt":       ("राजनीति, नेता, संसद, सरकार, चुनाव", ["parliament building india", "indian flag", "podium microphones", "ballot voting"], ["politics"]),
    "military_defence":    ("सेना, वायुसेना, नौसेना, मिसाइल, रक्षा", ["soldiers parade", "fighter jet", "navy warship", "military helicopter"], ["defence"]),
    "success_inspiration": ("सफलता, प्रेरणा, संघर्ष की कहानी, उपलब्धि", ["graduation celebration", "mountain summit sunrise", "happy student"], ["inspiring"]),

    # ---- entertainment
    "cinema_movie":        ("फ़िल्म, बॉक्स ऑफ़िस, सिनेमा", ["cinema seats", "movie theater", "film camera"], ["entertainment"]),
    "music_concert":       ("संगीत, कॉन्सर्ट, गाने", ["concert stage lights", "music concert", "microphone stage"], ["entertainment"]),
    "tv_streaming":        ("टीवी शो, वेब सीरीज़, OTT", ["television remote", "watching tv", "tv screen"], ["entertainment"]),

    # ---- last resort
    "news_generic":        ("कोई और विषय", ["newspaper", "newspapers stack", "news microphone"], ["india", "business", "sports", "science", "tech", "entertainment", "jobs", "yojana", "defence", "inspiring", "politics"]),
}


def prompt_list() -> str:
    """Topic list shown to Gemini."""
    return "\n".join(f"- {k}: {v[0]}" for k, v in TOPICS.items())
