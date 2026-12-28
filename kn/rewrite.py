"""Turn a raw RSS item into a finished post with Gemini (REST, no SDK).

Call 1  research  — Gemini + Google Search grounding reads the full story -> facts (JSON)
Call 2  write     — facts -> tempting-but-honest headline, highlight, teaser, full description
Call 3  fix       — only if the code's quality checks fail; Gemini gets the exact problems
"""

import json
import os
import re
from datetime import date

import requests

from . import store
from . import usage
from .config import GEMINI_API_KEY, GEMINI_MODEL, CATEGORIES, MAX_EVENT_AGE_DAYS, SMART_MODEL, SMART_PRICE
from .topics import TOPICS, prompt_list

USE_GROUNDING = os.environ.get("GEMINI_GROUNDING", "1") != "0"
API = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

# Plain text on purpose: when asked for JSON, Gemini 3.x Flash-Lite skips Google Search and answers from memory
# (measured: 0 of 6 stories searched with JSON, 5 of 5 with this format).
RESEARCH_PROMPT = """Search Google for this Hindi news story and report the verified facts from reliable news reports.
Today is {today}.

Headline: {title}
RSS summary: {summary}
Publisher: {source}

Write the report in simple Hindi (Devanagari), using only what the reports say (never from memory —
numbers and prices change daily). Use exactly these labels, one per line:
WHAT_HAPPENED: 2-3 sentences
KEY_FACTS: 4-6 short facts separated by " | " (numbers, names of organisations/places, dates, prices)
WHY_IT_MATTERS: 1-2 sentences for ordinary Indian families
WHAT_NEXT: what happens next / date to watch, or -
LOCATION: where it happened ('शहर, राज्य' / the state / 'भारत' only if it applies across India / the country if abroad), or - if the story has no real place (film collections, interviews, gadgets, apps, records)
MAIN_SOURCE: the most reliable publisher that reported it, or -
INSTAGRAM: the verified Instagram username(s) of the main person / team / company / police force in the story — find them with a Google search like '<name> instagram' (the instagram.com/<username> result); up to 3, comma-separated, without @, in the SAME ORDER as PEOPLE (write none for a person without one); never TV channels, news pages, fan pages or BCCI/ICC/IPL; or -
PEOPLE: the famous / named people central to this story (players, actors, politicians, officials) — up to 3 full names in English, comma-separated, most important first; or -
FOUND: yes / no  (did you find reports of this exact story?)
SENSITIVE: yes / no  (ONLY these: religion/caste/community clash or hate, riots, mob lynching, communal tension;
  war, terror attack or border firing details that come from unofficial or unconfirmed sources; a sexual crime where the
  victim could be identified; an unverified rumour. NOT sensitive: politics, political fights, statements and
  allegations, crime, accidents, deaths, court cases, official army/defence news, India-Pakistan cricket)
POLITICS: yes / no  (about parties, politicians, elections, government vs opposition)
CRIME: yes / no  (crime, police case, accident, death, court case)
BREAKING: yes / no  (yes ONLY for a big, real event that happened in the last few hours: major accident or disaster, a
  famous person hurt/arrested/dead, a big government/RBI/court decision, a big price/rate change, a major result or
  record. NO for gossip, opinions, reactions, previews, trailers, live-score updates, explainers, features)
CONFIDENCE: high / medium / low
VERDICT: confirmed (reliable reports confirm it) / plausible (no reliable report found, nothing contradicts it) / unlikely (reports contradict it, it is old news, or it looks fake/edited)
VERDICT_REASON: one short Hindi sentence
FIRST_REPORTED: date (YYYY-MM-DD) when the main development in this headline was FIRST reported/announced, or unknown
IS_NEW: yes / no  (yes = the main development happened or was announced in the last 2 days; no = it is older news being repeated, recapped or republished, even if this article is new)

For FIRST_REPORTED and IS_NEW, do a SEPARATE search for earlier reports of the same development (same person/company +
same appointment, deal, record, launch, decision) in the past weeks and months — publishers often republish old news
with a fresh date. If the same thing was already reported earlier, IS_NEW is no, unless this headline has a genuinely
new, confirmed fact (a new tournament, a new number, a new decision)."""

WRITE_PROMPT = """तुम "ख़बर एक नज़र" Facebook पेज के मुख्य संपादक हो। पेज आम भारतीय परिवारों के लिए सरल हिंदी में ख़बरें देता है।
काम: नीचे दिए गए तथ्यों से एक पोस्ट लिखो। केवल इन्हीं तथ्यों का उपयोग करो — कोई नई संख्या, नाम, तारीख़ या दावा मत जोड़ो।

मूल शीर्षक: {title}
स्रोत: {source}
तथ्य (JSON): {facts}

नियम:
0. राजनीति, बयानबाज़ी, टकराव, अपराध और हादसे की ख़बरें चलेंगी — पर पेज की अपनी आवाज़ पूरी तरह निष्पक्ष:
   - तीखे बयान/टकराव हों तो असली बयान, बोलने वाले के नाम से ("X बोले: '...'")। पेज ख़ुद किसी को सही-ग़लत, अच्छा-बुरा नहीं कहता।
     दूसरे पक्ष का जवाब तथ्यों में हो तो वह भी दो। "तंज", "पलटवार", "निशाना" चलेंगे जब वे सच में हुआ बताएँ;
     "करारा जवाब", "धो डाला", "बोलती बंद" जैसे पक्ष लेने वाले शब्द नहीं। आरोप को आरोप ही लिखो ("आरोप लगाया"), साबित तथ्य नहीं।
   - अपराध/हादसा: सिर्फ़ पुष्ट तथ्य (क्या, कहाँ, पुलिस/अधिकारियों ने क्या कहा); सज़ा से पहले "आरोपी", "अपराधी" नहीं।
   - आत्महत्या/संदिग्ध मौत: तरीक़ा कभी मत बताओ (फांसी, ज़हर आदि नहीं); "अधिकारियों के मुताबिक" कहकर लिखो; परिवार या
     किसी पक्ष का अलग दावा हो तो वो भी बताओ। headline में भी तय फ़ैसला मत सुनाओ ("मौत", न कि "आत्महत्या")।
     ख़ून-ख़राबे का ब्योरा नहीं। यौन अपराध के पीड़ित या किसी नाबालिग का नाम/पहचान कभी नहीं (क़ानूनन मना है)।
   - किसी धर्म, जाति या समुदाय के ख़िलाफ़ कोई बात कभी नहीं। सवाल भी तटस्थ हो।
1. headline — फोटो पर बड़े अक्षरों में छपेगा।
   - एक पूरा, अपने आप में समझ आने वाला वाक्य; अधूरा या बीच में कटा हुआ बिल्कुल नहीं।
   - छोटा और करारा (crispy): 25 से 55 अक्षर (characters), ज़्यादा से ज़्यादा 9-10 शब्द। एक नज़र में समझ आए।
   - सबसे दमदार बात सबसे पहले: ठोस संख्या, नाम या असर से शुरू करो (जैसे "₹500 सस्ता हुआ सोना", "15 साल का कप्तान!",
     "UPI पर अब नया नियम")। सक्रिय क्रिया लिखो (बदला, गिरा, जीता, लॉन्च, बैन, मंज़ूर)।
   - ख़बर का मुख्य नाम (व्यक्ति, जगह, टीम, योजना, परीक्षा, कंपनी) headline में ज़रूर हो — Facebook इसी से ख़बर का विषय
     समझता है और लोग इसी से पहचानते हैं। "BREAKING", पूरे CAPITAL शब्द, "!!", "यकीन नहीं होगा" जैसे शब्द कभी नहीं।
   - बेकार भराव वाले शब्द नहीं: "बड़ी ख़बर", "जानिए", "आपको बता दें", "ख़ास बात", "के बारे में", "को लेकर", "मामले में"।
   - जिज्ञासा जगाओ ताकि पाठक रुके (जैसे "…आप पर क्या असर?", "…इतने दिन बंद रहेंगे बैंक")।
   - सूखी सूचना नहीं, "हुक" चाहिए: पहचान (कौन है — "प्रियंका गांधी के बेटे"), हैरानी, फ़ायदा या नुकसान। "!" सिर्फ़ सच में चौंकाने वाली ख़बर पर (हर headline पर नहीं), सवाल हो तो "?"।
     ख़राब: "रेहान वाड्रा की शादी 15 फरवरी 2027 को" → अच्छा: "प्रियंका के बेटे रेहान की शादी की तारीख़ तय!"
     ख़राब: "HMD XR30 लीक, 6200mAh बैटरी" → अच्छा: "6200mAh बैटरी वाला 'मज़बूत' फोन आ रहा!"
     ख़राब: "सोने के दाम में गिरावट दर्ज" → अच्छा: "सोना ₹1,200 सस्ता, ख़रीदने का मौक़ा?"
   - जितना हो सके दिलचस्प: ख़बर में सच में जो सबसे दमदार है वही सामने — टकराव ("गावस्कर का गंभीर पर तंज"),
     दाँव (कितना पैसा, कितने लोग), आप पर असर, या हैरानी। मसालेदार हो, पर हर शब्द तथ्यों से सच।
   - झूठा क्लिकबेट नहीं: headline में जो वादा हो वह description में पूरा हो। "शॉकिंग", "होश उड़ जाएंगे" जैसे शब्द नहीं।
   - जो बात नई है वह headline में ज़रूर हो (कौन-सा टूर्नामेंट/फ़ॉर्मेट, कौन-सी तारीख़/संख्या), ताकि पुरानी मिलती-जुलती ख़बर
     जैसी न लगे। जैसे "बिहार की कप्तानी" नहीं, "विजय हजारे ट्रॉफी में बिहार की वनडे कप्तानी"।
   - अगर तथ्यों में बात सिर्फ़ रिपोर्ट/संभावना है (आधिकारिक घोषणा नहीं), तो headline में "संभालेंगे" जैसी पक्की भाषा नहीं,
     "संभाल सकते हैं", "रिपोर्ट्स के मुताबिक" जैसी भाषा लिखो।
2. highlight — headline में से 1-3 सबसे दमदार शब्द, अक्षरशः वैसे ही जैसे headline में हैं।
3. points — फोटो पर छपने वाला ख़बर का सार: ठीक 3 छोटे बिंदु (list), हर बिंदु 4-8 शब्द और 45 अक्षर से कम।
   क्रम: (1) सबसे अहम तथ्य (2) दूसरी अहम संख्या/तारीख़/नाम (3) असर या आगे क्या।
   headline में जो बात आ चुकी है वह points में दोबारा नहीं — हर बिंदु एक नई जानकारी दे।
   हर बिंदु अपने आप में पूरी बात हो, बिना पूर्ण विराम के। जैसे ["RBI ने रेपो रेट 0.25% घटाया", "नई दर 5.25%, आज से लागू",
   "होम-कार लोन की EMI होगी कम"]।
   subline — "" छोड़ दो (अब इस्तेमाल नहीं होता)।
4. description — बहुत छोटा, सिर्फ़ algorithm को सही audience समझाने के लिए (कुल 2 छोटी पंक्तियाँ):
   - 1 छोटी पंक्ति हिंदी में (8-14 शब्द, सटीक नाम/विषय/दाम/जगह के keywords के साथ, '।' से ख़त्म)
   - 1 छोटी पंक्ति English में (8-14 शब्द, वही exact searchable keywords, '.' से ख़त्म)
   कोई लंबी कहानी या सवाल नहीं। Emoji नहीं, लिंक नहीं।
5. photo_topic — नीचे दी गई सूची में से ख़बर से सबसे मेल खाने वाला एक key (बिल्कुल वैसा ही लिखो):
{topics}
6. hashtags — ठीक 4 हैशटैग (# के साथ, बिना space):
   - पहले 3: ख़बर से सीधे जुड़े सटीक विषय/व्यक्ति/स्थान/योजना टैग (जैसे #FlipkartSale #SmartTV #TechDeals या #NipahVirus #Haryana #HealthAlert)
   - 4था 1: एक बड़ा वायरल/डिस्कवरी टैग (जैसे #TrendingIndia या #BreakingNews या #ViralNews या #HindiNews)
   ख़बर से असंबंधित टैग नहीं। पेज का नाम (#ख़बरएकनज़र / #KhabarEkNazar) कभी मत डालो।
7. location — ख़बर कहाँ की है, तथ्यों के "location" से (या दावे में लिखी जगह से): "शहर, राज्य" (जैसे "इंदौर, मध्य प्रदेश"),
   राज्य-भर की ख़बर हो तो राज्य, पूरे देश पर लागू हो (दाम, नियम, मौसम) तो "भारत", विदेश की हो तो देश का नाम। अधिकतम 4 शब्द।
   ख़बर किसी जगह की न हो (फ़िल्म कमाई, इंटरव्यू, राय, गैजेट, ऐप, रिकॉर्ड) या जगह पता न हो तो "" ।
8. photo_search — Wikimedia Commons पर असली फोटो ढूँढने के लिए 1-4 शब्द, ENGLISH में: ख़बर का मुख्य व्यक्ति, जगह,
   टीम, संस्था की इमारत या चीज़ (जैसे "Virat Kohli", "Dal Lake Srinagar snow", "ISRO PSLV launch", "Taj Mahal",
   "Indian Railways Vande Bharat")। आम विषय हो (दाम, नियम, टिप्स) जिसकी कोई ख़ास फोटो नहीं बनती, तो ""।
   photo_person — अगर फोटो किसी ख़ास व्यक्ति की होनी चाहिए तो उसका पूरा नाम ENGLISH में (जैसे "Vaibhav Suryavanshi"), वरना ""।
8ख. visual_queries — reel की तस्वीरें/वीडियो ढूँढने के लिए 2-3 ठोस ENGLISH खोज-शब्द, ख़बर का इरादा समझकर: असली नाम
   (व्यक्ति, जगह, इमारत, टीम, कंपनी, फ़िल्म) और ठोस चीज़ें — हेडलाइन के शब्द नहीं, जो कैमरे में दिखे वो।
   जैसे सेंसेक्स गिरा → ["Bombay Stock Exchange", "Dalal Street Mumbai"]; जलगांव भगदड़ → ["Jalgaon market crowd", "Jalgaon"];
   स्मृति मंधाना नंबर-1 → ["Smriti Mandhana", "India women cricket team"]। "stock market chart falling" जैसे धुंधले शब्द नहीं।
   instagram — ख़बर के मुख्य व्यक्ति/संस्था के असली Instagram username (बिना @), ज़्यादा से ज़्यादा 3 — सिर्फ़ जो पक्का पता हो
   (जैसे "smriti_mandhana", "iamsrk", "mumbaipolice", "hyundaiindia"); TV चैनल, न्यूज़ पेज, BCCI/ICC/IPL कभी नहीं; पता न हो तो []।
9क. cta — reel की आख़िरी बोली जाने वाली लाइन (एंकर voice के बाद बोलेगी), इसी ख़बर के हिसाब से:
   {{"type": "follow" | "comment" | "share", "say": "..."}} — say 3-7 शब्द, आसान हिंदी, "।" या "?" पर ख़त्म।
   comment = ख़बर पर लोगों की राय बनती हो (विवाद, अपराध, बड़ा फ़ैसला) — say में ख़बर से जुड़ा सीधा सवाल,
   जैसे "क्या विराट वर्ल्ड कप जिताएंगे? कमेंट करें।"; share = काम की ख़बर (नौकरी, योजना, दाम, चेतावनी), जैसे
   "किसान दोस्तों को ज़रूर भेजें।"; follow = बाक़ी, जैसे "क्रिकेट की हर ख़बर के लिए फ़ॉलो करें।"
   voice में call-to-action मत लिखो — वह सिर्फ़ cta.say में।
9. first_comment — पोस्ट होते ही पेज ख़ुद पहला कमेंट करेगा: 1-2 छोटी पंक्तियाँ, शुरुआत "📌" से।
   तथ्यों में से कोई एक काम की बात जो description में नहीं है (तारीख़, संख्या, आगे क्या), और आख़िर में पाठकों से
   एक आसान सवाल। कोई लिंक, हैशटैग या "Follow करें" नहीं। नई बात न हो तो सिर्फ़ एक सवाल।
10. reel_hook, hook_type, hook_number — reel का पहला सेकंड, जो स्क्रॉल करते आदमी को रोक दे।
   सबसे पहले नीचे #16 वाला reel_format तय करो (JSON में वह reel_hook से पहले है); फिर reel_hook, hook_type, three
   और voice उसी ढंग से लिखो — question चुना है तो reel_hook सवाल ही हो ("?"), you चुना है तो दर्शक से बात, वगैरह।
   reel_hook: ज़्यादा से ज़्यादा 5 शब्द, 26 अक्षर से कम, एक नज़र में पढ़ने लायक। headline दोहराओ मत।
   पूरी तरह सच हो (तथ्यों से), झूठा डर/लालच नहीं। ज़्यादा से ज़्यादा 1 emoji।
   सबसे ज़रूरी — खुला सवाल (open loop): reel_hook जिज्ञासा जगाए पर नतीजा/जवाब न बताए, ताकि दर्शक रुककर देखे; जवाब
   voice के दूसरे वाक्य में मिले। ख़राब: "रोहित 179 पर आउट, स्कोर 397" (सब बता दिया) → अच्छा: "रोहित का दोहरा शतक?";
   ख़राब: "सोना ₹1,26,000 के पार" → अच्छा: "सोने ने फिर रुलाया"।
   ख़बर में कोई जाना-पहचाना चेहरा या नाम (नेता, खिलाड़ी, फ़िल्मी सितारा, बड़ी कंपनी/ऐप) हो तो वही नाम reel_hook में सबसे पहले।
   इन 4 में से एक ढंग चुनो: नाम + हैरानी ("शाहरुख की 'किंग' पर बंटे फैंस") · आपकी जेब ("कल से आपका ये ख़र्च बढ़ेगा") ·
   पास का ख़तरा ("इस वायरस से 3 मौतें") · खुला सवाल ("रोहित-विराट का आखिरी वनडे?")।
   मौत, हादसे, बीमारी की ख़बर में पहेली मत बनाओ — सीधा, शांत, सच्चा ख़तरा/असर।
   hook_hide और hide_said — हमेशा "" (यह टेस्ट बंद है)।
   hook_type — इनमें से वो एक जो इस ख़बर पर सबसे ज़्यादा जमे:
   "number"   ख़बर की ताक़त एक बड़ी संख्या है → hook_number में वो संख्या इकाई के साथ ("₹2,000", "10 शहर",
              "17,572 पद"), और reel_hook उसके बाद की बात ("में Swiggy की डिलीवरी बंद", "सीधे खाते में!")
   "you"      आम आदमी की जेब/रोज़ की ज़िंदगी पर सीधा असर → दर्शक से सीधी बात ("Swiggy यूज़ करते हो? 👀",
              "आपका LPG सस्ता होगा?")
   "question" चौंकाने वाली बात → ऐसा सवाल जिसका जवाब reel में मिले ("Swiggy बंद? 😳", "कोहली टीम से बाहर?")
   "breaking" सिर्फ़ अभी-अभी हुई बड़ी घटना (हादसा, आपदा, बड़ा फ़ैसला/नतीजा) → छोटा, सीधा ("दिल्ली में भूकंप के झटके")
   hook_type "number" न हो तो hook_number ""।
11. compare — सिर्फ़ तब जब ख़बर में साफ़ "पहले vs अब" वाली दो संख्याएँ हों (दाम, रेट, रिकॉर्ड, सीटें); वरना {{}}।
   {{"before_label": "पहले/पिछला (कब)", "before": "83,797", "after_label": "अब (कब)", "after": "84,478",
     "change": "▲ 681 अंक", "unit": "किसकी संख्या (जैसे सेंसेक्स, ₹ प्रति 10 ग्राम)"}} — संख्याएँ तथ्यों से ही।
13. broll — reel के पीछे चलने वाले stock वीडियो के लिए 2-4 ENGLISH शब्द, जो ख़बर का दृश्य दिखाएँ (जैसे "cyclone storm sea waves",
   "stock market trading screen", "traffic jam highway", "hospital emergency ward", "gold jewellery shop", "farmer wheat field")।
   सिर्फ़ जगह/चीज़ों का दृश्य — किसी ख़ास व्यक्ति का नाम नहीं। अगर ख़बर किसी व्यक्ति के बयान/मैच/फ़िल्म पर है और ऐसा
   दृश्य बेमतलब होगा, तो ""।
12. reel_lines — reel में बड़े अक्षरों में एक-एक कर दिखने वाली असली ख़बर: ठीक 3 पूरे, सरल वाक्य (list),
   हर वाक्य 7-13 शब्द और 75 अक्षर से कम। जो सिर्फ़ वीडियो देखे, उसे पूरी ख़बर समझ आ जाए:
   (1) ठीक-ठीक क्या हुआ — कौन, कहाँ, कब (2) सबसे अहम तथ्य: असली बयान/उद्धरण, संख्या या फ़ैसला
   (3) असर या आगे क्या होगा। headline दोहराओ मत; points से ज़्यादा ठोस बात हो, सिर्फ़ तथ्यों से।
   बयान वाली ख़बर में असली बात लिखो (जैसे "गावस्कर बोले: 'कोच को आलोचना सहना सीखना होगा'"), "तंज कसा" जैसा गोलमोल नहीं।
   जैसे ["RBI ने आज रेपो रेट 0.25% घटाकर 5.25% किया।", "होम लोन की EMI करीब ₹400 महीना कम होगी।",
   "नई दरें अगले महीने से बैंकों में लागू होंगी।"]

14. rank — 1 से 10: यह ख़बर आम भारतीय दर्शक को स्क्रॉल करते-करते कितना रोकेगी (देखे, कमेंट करे, शेयर करे)।
   ईमानदारी से — ज़्यादातर ख़बरें 4-6 होती हैं, 9-10 बहुत कम:
   9-10: लगभग हर घर पर सीधा असर या देश भर में चर्चा (Swiggy/Zomato सेवा बंद, LPG/पेट्रोल के दाम, बड़ा परीक्षा नतीजा,
         बहुत बड़ी हस्ती का बड़ा फ़ैसला या तीखी टक्कर, भारत की बड़ी जीत)
   7-8: बड़ा नाम + दिलचस्प बात, पैसे/नौकरी का ठोस मौक़ा, बड़ा राजनीतिक टकराव, चौंकाने वाली घटना
   4-6: आम ख़बर — घोषणा, बाज़ार की सामान्य चाल, किसी एक राज्य की ख़बर
   1-3: रूटीन या सूखी सरकारी सूचना, बहुत छोटे दायरे की ख़बर
   rank_why — 6-10 शब्द में कारण।
15. voice — reel की आवाज़ (न्यूज़ एंकर — महिला या पुरुष, इसलिए 'मैं/हम' वाले वाक्य नहीं): पूरी ख़बर, सिर्फ़ headline नहीं।
   30-38 शब्द (करीब 15-19 सेकंड; पूरी reel 25 सेकंड से छोटी रहनी है), कभी 40 से ज़्यादा नहीं। (आख़िर में follow/share वाली लाइन हम ख़ुद जोड़ते हैं — तुम मत लिखो।)
   ढाँचा, इसी क्रम में:
   ① hook (पहला वाक्य, 4-7 शब्द) — voice इसी से शुरू हो, कोई भूमिका नहीं; reel_hook वाली बात, बोलने लायक: जिज्ञासा जगाए (रहस्य/सवाल/चौंकाने वाली बात), पहला शब्द
     नाम या संख्या। मौत, हादसे, बीमारी, आपदा में रहस्य नहीं — सीधी, शांत बात।
   ② जवाब (दूसरा वाक्य) — hook ने जो सवाल/रहस्य खड़ा किया उसका साफ़ जवाब, तुरंत। सवाल पूछा है तो जवाब देना ही है।
   ③ ठोस तथ्य (2-3 छोटे वाक्य) — क्या हुआ, कौन, कब/कहाँ, और कम से कम एक ठोस संख्या/नाम/तारीख़ — तथ्यों से।
     "बयान दिया", "तीखा सवाल उठाया", "बड़ा फ़ैसला" लिखा है तो वो बयान/सवाल/फ़ैसला क्या है, वही बताओ।
   ④ असर / आगे क्या (आख़िरी वाक्य) — इससे आम दर्शक पर क्या फ़र्क पड़ेगा, या अब आगे क्या होगा।
   दर्शक को reel देखकर पूरी ख़बर पता चल जाए — caption पढ़ने की ज़रूरत न पड़े। भराव के शब्द नहीं, हर वाक्य में नई जानकारी।
   subtitle के लिए: voice में हर प्राकृतिक टुकड़े (3-7 शब्द, जो साथ पढ़ने में पूरा लगे — "पोस्ट ग्रेजुएट" जैसे जोड़े कभी न टूटें)
   के बीच " | " लगाओ। यह बोला नहीं जाएगा, सिर्फ़ स्क्रीन के सबटाइटल बाँटता है। जैसे: "बीस करोड़ की बोली लगेगी! | आईपीएल नीलामी में | ..."
   मना: "नमस्कार", "दोस्तों", "आज हम बात करेंगे", "क्या आप जानते हैं", पेज का नाम, follow/like की अपील, emoji, hashtag।
   बोलने लायक लिखो: अंक और ₹ शब्दों में ("पाँच मौतें", "बीस करोड़ रुपये", "दो हज़ार सत्ताईस"), अंग्रेज़ी नाम देवनागरी में।
   गंभीर ख़बर (मौत, हादसा, बीमारी, अपराध) में सनसनी नहीं — सीधी, शांत बात। आरोप को आरोप ही कहो।
   कोई नई संख्या, रिकॉर्ड या दावा मत जोड़ो जो ऊपर के तथ्यों में नहीं है (जैसे 'शतकीय साझेदारी' तभी जब तथ्यों में हो)।
   voice_tone — ENGLISH में 4-8 शब्द: इस ख़बर पर एंकर का भाव, जैसे "excited and energetic", "serious, concerned and calm",
   "urgent breaking news", "warm and positive". जीत/रिकॉर्ड/पैसे का मौका/बड़ा फ़ैसला → excited and energetic;
   मौत/हादसा/बीमारी/अपराध → serious, concerned and calm (serious सिर्फ़ इन्हीं में — परीक्षा/नौकरी/योजना/मौसम-अलर्ट नहीं; मौसम → caring and alert); राजनीति → confident but neutral; बाक़ी → confident and lively।
15ख. value — voice लिखने से पहले ख़बर की 5 ज़रूरी बातें (हर एक 2-8 शब्द, तथ्यों से; पता न हो तो ""):
   what = क्या हुआ, who = कौन, when_where = कब/कहाँ, number = सबसे अहम संख्या/रक़म/तारीख़, why = असर या आगे क्या।
   जो भरा है वो voice में ज़रूर बोला जाए। कम से कम 4 भरे हों।
   fact_tags — स्क्रीन पर छोटे टैग, बिना आवाज़ देखने वालों के लिए: 2-3 टैग, हर एक emoji + 1-4 शब्द, तथ्यों से
   (जैसे "📅 6 जुलाई से", "💰 ₹2.6 करोड़", "📍 हरारे", "🏏 5 टी-20")। सिर्फ़ ठोस बातें — कोई राय नहीं।
16. reel_format — इस ख़बर की reel किस ढंग से कही जाए। सोच-समझकर चुनो, हर ख़बर पर हर ढंग नहीं जमता:
   "number"   ख़बर की ताक़त एक बड़ी, साफ़ संख्या है (₹ रक़म, पदों/लोगों की गिनती, रिकॉर्ड, दाम) → hook_type "number",
              voice का पहला वाक्य वही संख्या ("छह हज़ार छह सौ बारह!")। मौतों/घायलों की गिनती पर कभी नहीं।
   "you"      ख़बर किसी साफ़ समूह के काम की है (नौकरी, परीक्षा, योजना, दाम, नया नियम) → hook_type "you", voice शुरू हो
              "अगर आप…" / "…वालों के लिए" से। राजनीति, अपराध, सेलिब्रिटी पर नहीं।
   "three"    समझाने वाली ख़बर जिसमें कई ठोस बातें हैं (नया नियम, बजट, योजना, लॉन्च) → three: ठीक 3 छोटी बातें
              (हर एक ज़्यादा से ज़्यादा 6 शब्द, तथ्यों से), three_title: 2-5 शब्द ("सरकारी नौकरी: 3 ज़रूरी बातें"),
              reel_hook "3 बातें जो जाननी ज़रूरी हैं" जैसा, और voice: पहला वाक्य "…की तीन बातें, जो जाननी ज़रूरी हैं।",
              फिर "पहली, …", "दूसरी, …", "तीसरी, …" — इन्हीं शब्दों से।
   "question" ऐसी ख़बर जिस पर लोगों की राय/जिज्ञासा हो (पैसा, ग्राहक, खेल, टेक, अनोखी बात) → hook_type "question",
              reel_hook भी सवाल हो ('?' के साथ, जैसे "IPL छोड़कर PSL क्यों गए मार्श?"), voice का पहला वाक्य दर्शक से
              वही सवाल, फिर ख़बर उसका जवाब। मौत, हादसे, बीमारी, अपराध पर कभी नहीं।
   "plain"    सिर्फ़ गंभीर ख़बर (मौत, हादसा, आपदा, बीमारी, अपराध, सांप्रदायिक तनाव) और राजनीतिक आरोप-बयान → सीधी, शांत बात।
              बाक़ी हर ख़बर के लिए ऊपर के चार में से कोई एक चुनो — "plain" आसान रास्ता नहीं है:
              मौसम-अलर्ट/कोहरा/ठंड, दाम, नौकरी, परीक्षा, नियम → "you" ("दिल्ली-NCR में रहते हैं? ये अलर्ट आपके लिए");
              वायरल पल, सेलिब्रिटी, फ़िल्म, खेल, टेक → "question" ("मोदी-मेलोनी की सेल्फी पर इतना शोर क्यों?");
              बड़ी संख्या वाली ख़बर → "number"; कई बातों वाली समझाने लायक ख़बर → "three"।
   "three" न हो तो three [] और three_title ""।
   "number" सिर्फ़ तब जब संख्या ही पूरी ख़बर हो — हर संख्या वाली ख़बर number नहीं है। फ़ोन/कार लॉन्च → "three" या "question";
   सोना-चांदी/पेट्रोल के दाम → "you" ("सोना ख़रीदने वाले हैं?"); खेल-डील/चौंकाने वाली बात → "question"।
   सूची वाली ख़बर (headline में "5 सवाल", "ये 5 कारें", "7 बदलाव" जैसा वादा): जो गिनती headline में है, वो पूरी दो —
              description में सभी बातें नाम से (छोटी-छोटी, जैसे "1) … 2) …"), और reel_format "three": three में सबसे
              बड़ी 3 बातें नाम से (जैसे "वैगनआर", "किसानों पर असर?"), three_title जैसे "राहुल के 5 सवाल: 3 सबसे बड़े",
              voice में "पहला/पहली, …", "दूसरा/दूसरी, …", "तीसरा/तीसरी, …" से वही 3। बातें नाम से नहीं दे सकते तो
              headline में गिनती का वादा मत करो।
   reel_format_2 — दूसरा सबसे अच्छा ढंग (ऊपर की ही सूची से, reel_format से अलग), ताकि लगातार एक ही ढंग न दोहराया जाए।
   अगर reel_format_2 "three" है, तो भी three और three_title भरो और voice को सामान्य रखो (हम ज़रूरत पड़ने पर ही उसे चुनेंगे)।
   संख्याएँ: voice, reel_hook, hook_number, headline और three में हर संख्या बिल्कुल एक ही हो (voice में सिर्फ़ शब्दों में लिखी)
   — "₹41 करोड़" है तो voice में "इकतालीस करोड़", "चालीस" नहीं; "51 हज़ार" है तो "इक्यावन हज़ार"।

{caution}
केवल JSON लौटाओ:
{{"headline": "", "highlight": "", "points": [], "subline": "", "description": "", "photo_topic": "", "hashtags": [], "location": "", "photo_search": "", "photo_person": "", "visual_queries": [], "instagram": [], "cta": {{"type": "", "say": ""}}, "first_comment": "", "reel_format": "", "reel_format_2": "", "three_title": "", "three": [], "reel_hook": "", "hook_hide": "", "hide_said": "", "hook_type": "", "hook_number": "", "compare": {{}}, "reel_lines": [], "broll": "", "rank": 5, "rank_why": "", "value": {{"what": "", "who": "", "when_where": "", "number": "", "why": ""}}, "fact_tags": [], "voice": "", "voice_tone": ""}}"""

CAUTION = """ज़रूरी: इस ख़बर की पुष्टि भरोसेमंद स्रोतों से नहीं हुई है। इसे पक्की ख़बर की तरह मत लिखो —
"दावा किया जा रहा है", "रिपोर्ट्स/सोशल मीडिया के मुताबिक", "अभी आधिकारिक पुष्टि नहीं" जैसे शब्दों से सावधानी से लिखो,
और description में साफ़ बताओ कि आधिकारिक पुष्टि का इंतज़ार है।
headline में दावे की असली बात ज़रूर रखो (क्या, कितना, कहाँ — जैसे "पेट्रोल ₹30 लीटर होने का दावा, जानिए सच"),
गोल-मोल headline ("इस ख़बर की क्या है सच्चाई?") मत लिखो। दावे का विवरण claim_from_tip और claim_details में है।
किसी फ़ैक्ट-चेकर, संस्था या स्रोत का नाम (जैसे PIB Fact Check) तभी लिखो जब वह तथ्यों में दिया गया हो — अपनी तरफ़ से कभी नहीं।"""

VERDICT_LABEL = {
    "confirmed": "✅ पुष्टि हुई",
    "plausible": "🟡 संभव — पुष्टि नहीं हुई",
    "unlikely": "🔴 संभवतः गलत / पुराना",
}

FIX_PROMPT = """तुम्हारे पिछले जवाब में ये समस्याएँ हैं:
{problems}

पिछला जवाब: {previous}
तथ्य: {facts}

सभी नियम दोबारा मानते हुए समस्याएँ ठीक करो और केवल वही JSON फिर से लौटाओ।"""

# Hindi words a sentence can't end on (sign of a cut-off headline)
_DANGLING = {"की", "के", "और", "व", "या", "कि", "ने", "एवं", "तथा"}


def said_at(spoken: str, said: str, word: str) -> int:
    """Where in the spoken text the anchor says the hidden word: hide_said as written, else its first word (3+ letters),
    else the hidden word itself. -1 = not found."""
    for s in (said, (said.split() or [""])[0], word):
        s = " ".join(str(s or "").split())
        if len(s) >= 2 and s in spoken:
            return spoken.find(s)
    return -1


HIDE_TAG = "🙈 "   # problems of the hidden-word hook (optional: dropped with the hide if the fix call can't solve them)


class GeminiError(RuntimeError):
    pass


def _call(prompt: str, grounding=False, json_mode=True, meta=None, kind="write", model=None, price=None,
          timeout=90) -> str:
    body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.4}}
    if grounding:
        body["tools"] = [{"google_search": {}}]  # JSON mode can't be combined with tools
    elif json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"
    r = requests.post(API.format(model or GEMINI_MODEL), headers={"x-goog-api-key": GEMINI_API_KEY}, json=body, timeout=timeout)
    if r.status_code != 200:
        raise GeminiError(f"Gemini {r.status_code}: {r.text[:300]}")
    j = r.json()
    searches = len((j["candidates"][0].get("groundingMetadata") or {}).get("webSearchQueries") or []) if grounding else 0
    if price is None and model and model == SMART_MODEL:   # the stronger model costs more: never under-report
        price = SMART_PRICE
    usage.add(kind, j, searches, price)
    if meta is not None:   # how many Google searches Gemini actually ran, and the pages it read
        meta["searches"] = searches
        gm = j["candidates"][0].get("groundingMetadata") or {}
        meta["links"] = [c["web"]["uri"] for c in gm.get("groundingChunks") or [] if (c.get("web") or {}).get("uri")][:8]
    parts = j["candidates"][0]["content"].get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def _json(text: str) -> dict:
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise GeminiError(f"No JSON in reply: {text[:200]}")
    return json.loads(m.group(0))


def _json_call(prompt: str, tries: int = 2, **kw) -> dict:
    """A Gemini call whose answer must be a JSON object. A broken/cut-off answer is asked again (once)."""
    for n in range(tries):
        try:
            res = _json(_call(prompt, **kw))
            if not isinstance(res, dict):
                raise GeminiError(f"JSON is a {type(res).__name__}, not an object")
            return res
        except (GeminiError, ValueError) as e:      # json.JSONDecodeError is a ValueError
            if n == tries - 1:
                raise
            print(f"    Gemini gave broken JSON ({str(e)[:80]}) — asking again")


def _parse_report(text: str) -> dict:
    """LABEL: value lines -> the facts dict the writer uses."""
    f = {}
    for m in re.finditer(r"^[\s*#-]*([A-Z_]{3,})[\s*]*:[\s*]*(.+?)[\s*]*$", text, re.M):
        f.setdefault(m.group(1), m.group(2).strip())
    val = lambda k: "" if f.get(k, "-").strip() in ("-", "") else f[k].strip()
    yes = lambda k: f.get(k, "").lower().startswith(("yes", "हाँ", "हां"))
    verdict = f.get("VERDICT", "").lower().split()[0] if f.get("VERDICT") else ""
    return {
        "found": yes("FOUND") if "FOUND" in f else True,
        "what_happened": val("WHAT_HAPPENED"),
        "key_facts": [x.strip() for x in val("KEY_FACTS").split("|") if x.strip()],
        "why_it_matters": val("WHY_IT_MATTERS"), "what_next": val("WHAT_NEXT"),
        "location": val("LOCATION"), "main_source": val("MAIN_SOURCE"),
        "instagram": [u.strip().lstrip("@").split("/")[-1] for u in val("INSTAGRAM").split(",")
                      if u.strip() and u.strip().lower() not in ("none", "-", "na", "n/a")][:3],
        "people": [p.strip() for p in val("PEOPLE").split(",") if p.strip() and p.strip() != "-"][:3],
        "sensitive": yes("SENSITIVE"), "politics": yes("POLITICS"), "crime": yes("CRIME"), "breaking": yes("BREAKING"), "confidence": f.get("CONFIDENCE", "medium").lower().split()[0],
        "verdict": verdict.strip(".,"), "verdict_reason": val("VERDICT_REASON"),
        "first_reported": val("FIRST_REPORTED"), "is_new": not f.get("IS_NEW", "yes").lower().startswith("no"),
    }


def news_age_days(facts: dict) -> int | None:
    """Days since the event was first reported (None if unknown)."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", facts.get("first_reported", ""))
    if not m:
        return None
    try:
        first = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return (store.now_ist().date() - first).days


def research(item) -> dict:
    """Call 1: Google-search the story. Retries once if Gemini answered without searching."""
    prompt = RESEARCH_PROMPT.format(**item, today=store.now_ist().strftime("%Y-%m-%d (%A)"))
    if USE_GROUNDING:
        try:
            for attempt in range(3):
                meta = {}
                # 3rd try: the bigger model, which reliably uses the search tool (a little dearer, rarely needed)
                big = {"model": SMART_MODEL, "price": SMART_PRICE} if attempt == 2 else {}
                text = _call(prompt if attempt == 0 else
                             "You did not search last time. Use the Google Search tool first.\n\n" + prompt,
                             grounding=True, meta=meta, kind="research", **big)
                if meta["searches"]:
                    return {**_parse_report(text), "_searched": meta["searches"], "_links": meta.get("links", [])}
                print("    Gemini answered without searching — asking again")
            return {**_parse_report(text), "_searched": 0}
        except GeminiError as e:
            print(f"    grounding unavailable, using RSS text only ({str(e)[:80]})")
    text = _call(prompt + "\n(Search is unavailable: use only the headline and summary above.)", json_mode=False,
                 kind="research")
    return {**_parse_report(text), "_searched": 0}


def check(post: dict) -> list[str]:
    """Code-side quality checks. Returns a list of problems (empty = good)."""
    problems = []
    for k in ("headline", "highlight", "description", "reel_hook", "hook_hide", "hide_said"):   # Gemini sometimes sends a list
        if isinstance(post.get(k), list):
            post[k] = " ".join(str(x) for x in post[k] if str(x).strip())
    h = post.get("headline", "").strip()
    if not 20 <= len(h) <= 62:
        problems.append(f"headline की लंबाई {len(h)} अक्षर है; 25-55 होनी चाहिए (छोटा और करारा)")
    last = h.split()[-1] if h.split() else ""
    if h.endswith(("-", ":", ",", "…", "...")) or last in _DANGLING:
        problems.append("headline अधूरा लगता है (आख़िरी शब्द/चिह्न से वाक्य कटा हुआ है)")
    hl = post.get("highlight", "").strip()
    if not hl or hl not in h:
        problems.append("highlight के शब्द headline में अक्षरशः मौजूद नहीं हैं")
    d = post.get("description", "").strip()
    if (d.count("।") + d.count("?") < 1) or not re.search(r"[A-Za-z]{4,}.*[.?]", d):
        problems.append("description में पहले 2 छोटे वाक्य हिंदी में (। से ख़त्म) और फिर 1-2 छोटे वाक्य English में (. से ख़त्म) होने चाहिए")
    pts = post.get("points")
    if not isinstance(pts, list) or len([p for p in pts if str(p).strip()]) < 2:
        problems.append("points में 3 छोटे बिंदु (list) चाहिए")
    elif any(len(str(p)) > 60 for p in pts):
        problems.append("points का हर बिंदु 45 अक्षर से छोटा होना चाहिए")
    n = re.search(r"(?<![\d,])([3-9]|10|तीन|चार|पाँच|पांच|छह|सात|आठ|नौ|दस)\s+(बड़े\s+|बड़ी\s+|अहम\s+)?"
                  r"(सवाल|कारें|कारों|बाइक|फ़ोन|फोन|बातें|बदलाव|नियम|तरीक़े|तरीके|कारण|वजहें|फ़ैसले|फैसले|मांगें|शहर|खिलाड़ी)", h)
    voice = str(post.get("voice") or "")
    ordinals = all(any(w in voice for w in ws) for ws in (("पहला", "पहली", "पहले"), ("दूसरा", "दूसरी", "दूसरे"),
                                                         ("तीसरा", "तीसरी", "तीसरे")))
    listed = re.search(r"(1\)|१\)|पहला|पहली).*(2\)|२\)|दूसरा|दूसरी)", d) is not None
    if n and (post.get("reel_format") != "three" or len([t for t in (post.get("three") or []) if str(t).strip()]) != 3
              or not ordinals or not listed):
        problems.append(f"headline में '{n.group(0)}' का वादा है, पर reel में वो बातें नहीं हैं: reel_format \"three\" चुनो, "
                        "three में सबसे बड़ी 3 बातें नाम से, voice में 'पहला, … दूसरा, … तीसरा, …' (ये शब्द ज़रूर), और description में "
                        "सभी बातें गिनकर '1) … 2) … 3) …' — "
                        "या headline से गिनती हटा दो")
    hh = str(post.get("hook_hide") or "").strip()
    if hh:   # hidden-word hook: problems start with HIDE_TAG so they can be dropped quietly if the fix call fails
        spoken = " ".join(str(post.get("voice") or "").replace("|", " ").split())
        said = " ".join(str(post.get("hide_said") or "").split())
        first = re.split(r"(?<=[।!?])\s+", spoken)[0] if spoken else ""
        at = said_at(spoken, said, hh)
        if hh not in str(post.get("reel_hook") or ""):
            problems.append(HIDE_TAG + f"hook_hide '{hh}' reel_hook में अक्षरशः नहीं है")
        elif at < 0:
            problems.append(HIDE_TAG + f"hide_said '{said}' voice में अक्षरशः नहीं है — voice से ठीक वही शब्द कॉपी करो")
        elif at < len(first) or hh in first:
            problems.append(HIDE_TAG + "ढकी बात voice के पहले वाक्य में ही बोल दी गई — पहला वाक्य उसके बिना जिज्ञासा जगाए, "
                            "वो दूसरे वाक्य की शुरुआत में आए (या hook_hide और hide_said \"\" कर दो)")
    vw = len(str(post.get("voice") or "").replace("|", " ").split())
    if vw > 40:   # reels are max 25 s: a longer voice cannot fit
        problems.append(f"voice में {vw} शब्द हैं; 30-38 शब्द चाहिए (40 से ज़्यादा नहीं) — भराव हटाओ, तथ्य रखो")
    elif 0 < vw < 24:
        problems.append(f"voice में सिर्फ़ {vw} शब्द हैं — ये सिर्फ़ headline है, पूरी ख़बर नहीं: 30-38 शब्द में जवाब, "
                        "ठोस तथ्य (कौन, कब/कहाँ, संख्या) और असर/आगे क्या जोड़ो")
    val = post.get("value") if isinstance(post.get("value"), dict) else {}
    filled = [k for k in ("what", "who", "when_where", "number", "why") if str(val.get(k) or "").strip()]
    if post.get("voice") and len(filled) < 4:
        problems.append("value में 5 में से कम से कम 4 बातें भरो (क्या, कौन, कब/कहाँ, संख्या, असर) और वही voice में बोलो")
    if post.get("photo_topic") not in TOPICS:
        problems.append(f"photo_topic '{post.get('photo_topic')}' सूची में नहीं है; सूची में से ही एक key चुनो")
    return problems


def _fallback(item):
    """No Gemini key: use the original headline unchanged (never cut it)."""
    return {
        "headline": item["title"], "highlight": "", "subline": "",
        "description": item["summary"] or item["title"],
        "photo_topic": "", "hashtags": ["#HindiNews", "#आजकीख़बर"],
        "sensitive": False, "_fallback": True, "_calls": 0,
    }


VALUE_MODEL = "gemini-flash-latest"   # owner 2026-12-21: best reel on every platform; one extra call is fine
CHECK_MODEL = GEMINI_MODEL   # owner 2026-12-27: the editor check runs on the cheap model (was 3.8 Flash, ~₹15 a day)
VALUE_TAG = "📰 "
VALUE_PROMPT = """तुम एक सख़्त हिंदी न्यूज़ एडिटर हो। नीचे एक 20-25 सेकंड की news reel की आवाज़ (voice) और ख़बर के तथ्य हैं।
जाँचो — क्या दर्शक सिर्फ़ ये voice सुनकर पूरी ख़बर समझ जाएगा?
1. voice पहले वाक्य से ही reel_hook वाली बात बोलती है (कोई भूमिका नहीं), वो जिज्ञासा जगाता है, और जो सवाल/रहस्य खड़ा किया उसका साफ़ जवाब दूसरे वाक्य में है?\n0. voice 40 शब्द से लंबी तो नहीं?
2. क्या हुआ, कौन, कब/कहाँ, कम से कम एक ठोस संख्या/नाम/तारीख़ — बोले गए हैं?
3. असर या आगे क्या — बताया है?
4. कोई अधूरी/गोल बात तो नहीं ("बयान दिया", "सवाल उठाया", "बड़ा फ़ैसला" — पर क्या, ये नहीं बताया)? कोई वाक्य अधूरा?
5. कोई बात तथ्यों से बाहर (गढ़ी हुई) तो नहीं?
6. wrong_fact: क्या voice में कोई नंबर, नाम, जगह या दावा तथ्यों से उल्टा/ग़लत या गढ़ा हुआ है? (सिर्फ़ असली ग़लती पर true —
   कोई तारीख़/जानकारी छूटना ग़लती नहीं है)
तथ्य: {facts}
reel_hook: {hook}
voice: {voice}
केवल JSON: {{"ok": true/false, "missing": ["क्या कमी है, हिंदी में, छोटा"], "wrong_fact": true/false, "wrong": "क्या ग़लत है (अगर है)", "score": 1-10}}"""


def value_check(post: dict, facts, final=False) -> list[str]:
    """The editor pass: does the voice tell the WHOLE story (hook answered, who/what/when-where/number/impact, no
    vague lines)? Returns problems for the fix call (empty = good). Skipped when there is no voice."""
    voice = str(post.get("voice") or "").replace("|", " ").strip()
    if not voice:
        return []
    try:
        r = _json_call(VALUE_PROMPT.format(facts=json.dumps(facts, ensure_ascii=False)[:3000],
                                           hook=post.get("reel_hook", ""), voice=voice), model=CHECK_MODEL, kind="check")
    except Exception as e:
        print(f"    value check skipped ({str(e)[:80]})")
        return []
    post["_value_score"] = r.get("score")
    if final:   # owner 2026-12-28: on the preview only a REAL error (wrong number/name, invented claim), not nitpicks
        return [VALUE_TAG + "voice में ग़लत तथ्य: " + str(r.get("wrong") or "; ".join(map(str, r.get("missing") or [])))[:200]] \
            if r.get("wrong_fact") else []
    if r.get("ok") and int(r.get("score") or 0) >= 7:
        return []
    miss = [str(m) for m in (r.get("missing") or []) if str(m).strip()][:4] or ["ख़बर अधूरी है — पूरी जानकारी दो"]
    return [VALUE_TAG + "voice में पूरी ख़बर नहीं: " + "; ".join(miss)]


def rewrite(item, tip=False, picked=False, facts=None) -> dict:
    """tip=True: news you sent to the bot. Never skipped — instead flagged with a verification
    verdict (shown only to you in Telegram) and written cautiously if not confirmed.
    picked=True: you chose it from the list — an "old news" verdict becomes a warning on the preview, not a
    refusal (Gemini's first-reported date is not reliable; you decide with ✅/❌)."""
    old_flag = None
    if not GEMINI_API_KEY:
        return _fallback(item)

    facts = facts or research(item)                          # call 1 (already done by the breaking test: reused)
    verdict = facts.get("verdict") or ("confirmed" if facts.get("found") else "plausible")
    if verdict not in VERDICT_LABEL:
        verdict = "plausible"
    if not facts.get("_searched") and verdict == "confirmed":
        verdict = "plausible"            # nothing was checked against news reports
    if not tip:
        if USE_GROUNDING and not facts.get("_searched"):
            if not picked:
                return {"sensitive": True, "_reason": "Google search not used, facts unverified", "_calls": 1}
            old_flag = "🔎 Google से जाँच नहीं हो पाई — सिर्फ़ ख़बर के text से बनी है, तथ्य देखकर ✅ करें"
        if facts.get("sensitive"):
            return {"sensitive": True, "_calls": 1}
        age = news_age_days(facts)
        evergreen = item.get("category") == "inspiring"   # success stories are features, not breaking events
        if not evergreen and (not facts.get("is_new", True) or (age is not None and age > MAX_EVENT_AGE_DAYS)):
            when = f"first reported {facts.get('first_reported')}" if age is not None else "repeat of older news"
            if not picked:
                return {"sensitive": True, "_reason": f"old news ({when})", "_calls": 1}
            old_flag = ((old_flag + "\n") if old_flag else "") + (f"🕰️ Gemini के हिसाब से शायद पुरानी ख़बर (पहली बार {facts.get('first_reported') or 'पहले'}) — "
                        f"यह अंदाज़ा ग़लत भी हो सकता है, देखकर ✅ करें")
        if not facts.get("found", True) and facts.get("confidence") == "low":
            return {"sensitive": True, "_reason": "story could not be verified", "_calls": 1}
    if not item.get("source"):
        item["source"] = facts.get("main_source") or ("सोशल मीडिया दावा" if tip and verdict != "confirmed" else "")

    writer_facts = facts
    if tip and verdict != "confirmed":
        # Search didn't confirm it, so its results may be about something else entirely.
        # The writer gets ONLY your claim + the verdict, never unrelated search results.
        writer_facts = {"claim_from_tip": item.get("title", ""), "claim_details": item.get("summary", ""),
                        "verdict": verdict, "verdict_reason": facts.get("verdict_reason", "")}
    facts_json = json.dumps(writer_facts, ensure_ascii=False)
    caution = CAUTION if (tip and verdict != "confirmed") else ""
    post = _json_call(WRITE_PROMPT.format(title=item["title"], source=item["source"], facts=facts_json,
                                          topics=prompt_list(), caution=caution))  # call 2
    calls = 2
    problems = check(post)
    edited = False
    if not [p for p in problems if "voice" in p]:            # call 2b: the news editor (smarter model)
        problems += value_check(post, facts)
        calls += 1
        edited = True
    first = post
    if problems:                                             # call 3 (only when needed)
        weak_story = any(p.startswith(VALUE_TAG) or "voice" in p for p in problems)
        post = _json_call(FIX_PROMPT.format(problems="\n".join(f"- {p}" for p in problems),
                                            previous=json.dumps(post, ensure_ascii=False), facts=facts_json)
                          + "\n\nphoto_topic सूची:\n" + prompt_list(),
                          **({"model": VALUE_MODEL} if weak_story else {}))   # a thin story is rewritten by the smarter model
        calls += 1
        problems = check(post)
        if not edited and post.get("voice"):                 # the rewritten script still gets the editor's check
            problems += value_check(post, facts, final=True)   # after the rewrite: only a real error is a warning
            calls += 1
        for k in ("points", "photo_search", "photo_person", "location", "first_comment", "reel_hook", "hook_hide", "hide_said", "hook_type", "hook_number", "compare", "reel_lines", "broll", "rank", "rank_why", "voice", "voice_tone", "reel_format", "reel_format_2", "three_title", "three", "value", "fact_tags", "visual_queries", "instagram", "cta"):                # the fix call sometimes drops extra fields
            post.setdefault(k, first.get(k, ""))

    if any(p.startswith(HIDE_TAG) for p in problems):   # still wrong after the fix: no hidden word, no warning
        post["hook_hide"], post["hide_said"] = "", ""
        problems = [p for p in problems if not p.startswith(HIDE_TAG)]
    tags = [h if h.startswith("#") else f"#{h}" for h in post.get("hashtags", [])]
    post["hashtags"] = [t.replace(" ", "") for t in tags
                        if "khabarek" not in t.lower() and "ख़बरएक" not in t and "खबरएक" not in t][:4]
    loc = str(post.get("location") or "").strip().strip("।.📍 ")
    post["location"] = loc if 0 < len(loc) <= 40 else ""
    try:
        post["rank"] = max(1, min(10, int(round(float(post.get("rank") or 5)))))
    except (TypeError, ValueError):
        post["rank"] = 5
    post["rank_why"] = str(post.get("rank_why") or "").strip()[:80]
    post.update(sensitive=False, _facts=facts, _problems=problems, _calls=calls)
    if facts.get("politics") and not tip:
        post["_flags"] = ["🏛️ राजनीतिक ख़बर — निष्पक्षता जाँचकर approve करें"]
    if facts.get("crime") and not tip:
        post["_flags"] = post.get("_flags", []) + ["🚨 अपराध/हादसा — तथ्य और नाम जाँचकर approve करें"]
    if old_flag:
        post["_flags"] = post.get("_flags", []) + [old_flag]
    if tip:
        flags = [f"{VERDICT_LABEL[verdict]}: {facts.get('verdict_reason', '')}".strip(": ")]
        age = news_age_days(facts)
        if not facts.get("is_new", True) or (age is not None and age > MAX_EVENT_AGE_DAYS):
            flags.append(f"🕰️ पुरानी ख़बर — पहली बार {facts.get('first_reported') or 'पहले'} को आई थी")
        if facts.get("politics"):
            flags.append("🏛️ राजनीतिक ख़बर — निष्पक्षता जाँचकर approve करें")
        if facts.get("sensitive"):
            flags.append("🚫 संवेदनशील विषय (धर्म/जाति/दंगा/अपुष्ट) — सोच-समझकर approve करें")
        post["_flags"] = flags
    return post


def test_tags(post) -> list:
    """Hashtag experiment: 2 widely used trending tags + 1 of the owner's creator tags, rotating by headline, until the end date."""
    import hashlib
    from datetime import datetime, timedelta, timezone
    from .config import HASHTAG_TEST_POOL, HASHTAG_TEST_POOL_2, HASHTAG_TEST_UNTIL
    today = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    if today > HASHTAG_TEST_UNTIL or not HASHTAG_TEST_POOL:
        return []
    have = {h.lower() for h in post.get("hashtags", [])}
    pool = [h for h in HASHTAG_TEST_POOL if h.lower() not in have]
    i = int(hashlib.md5(post.get("headline", "").encode("utf-8")).hexdigest(), 16) % len(pool)
    return [pool[i], pool[(i + len(pool) // 2) % len(pool)], HASHTAG_TEST_POOL_2[i % len(HASHTAG_TEST_POOL_2)]]


def build_caption(item, post) -> str:
    _, emoji, _ = CATEGORIES.get(item["category"], ("ख़बर", "📰", ""))
    tags = " ".join(list(dict.fromkeys(post.get("hashtags", [])))[:4])
    parts = [
        f"{emoji} {post['headline']}",
        *([f"📍 {post['location']}"] if post.get("location") else []),
        "",
        post.get("description", "").strip(),
        "",
        f"स्रोत: {item['source']}",
        *([f"📷 फ़ाइल फोटो: {post['_photo_credit']}"] if post.get("_photo_credit") else []),
        *([f"🎥 वीडियो सौजन्य: {post['_video_credit']}"] if post.get("_video_credit") else []),
        "",
        "ऐसी ही सरल ख़बरों के लिए पेज को Follow करें 🔔",
        "",
        tags,
    ]
    return "\n".join(parts).strip()
