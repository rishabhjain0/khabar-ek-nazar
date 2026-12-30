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
काम: सबसे नीचे दी गई ख़बर और तथ्यों से एक पोस्ट लिखो। केवल इन्हीं तथ्यों का उपयोग करो — कोई नई संख्या, नाम, तारीख़ या दावा मत जोड़ो।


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
8क. visual_focus (owner 2026-12-28) — तस्वीरें ढूँढने से पहले तय करो कि दर्शक को स्क्रीन पर असल में क्या दिखना चाहिए —
   ख़बर का असली विषय, सिर्फ़ उसमें शामिल व्यक्ति नहीं:
   {{"what": "person" | "place" | "object" | "event", "show": "ENGLISH में, ठीक-ठीक क्या दिखे", "keywords": ["3-6 छोटे
   ENGLISH/हिंदी शब्द जो उस चीज़ की तस्वीर/caption में होंगे"]}}
   उदाहरण: "सारा अली खान ने खरीदा पहला घर" → {{"what": "place", "show": "Sara Ali Khan's new home and her griha pravesh
   with her mother", "keywords": ["home", "house", "griha pravesh", "puja", "घर", "गृह प्रवेश"]}} (सारा की आम फ़ोटो नहीं!);
   "कोहली का शतक" → {{"what": "person", "show": "Virat Kohli batting / celebrating a century", "keywords": ["century", "batting"]}};
   "ट्रेन पटरी से उतरी" → {{"what": "event", "show": "the derailed train at the site", "keywords": ["train", "derail"]}};
   "नई कार लॉन्च" → {{"what": "object", "show": "the new car", "keywords": [model name]}}।
   व्यक्ति की फ़ोटो तभी जब ख़बर ख़ुद उस व्यक्ति के बारे में हो (बयान, जीत, लुक)।
8ख. visual_queries — reel की तस्वीरें/वीडियो ढूँढने के लिए 2-3 ठोस ENGLISH खोज-शब्द — visual_focus.show वाली चीज़ के लिए
   (सिर्फ़ नाम नहीं: "Sara Ali Khan new home", "Sara Ali Khan griha pravesh"), ख़बर का इरादा समझकर: असली नाम
   (व्यक्ति, जगह, इमारत, टीम, कंपनी, फ़िल्म) और ठोस चीज़ें — हेडलाइन के शब्द नहीं, जो कैमरे में दिखे वो।
   जैसे सेंसेक्स गिरा → ["Bombay Stock Exchange", "Dalal Street Mumbai"]; जलगांव भगदड़ → ["Jalgaon market crowd", "Jalgaon"];
   स्मृति मंधाना नंबर-1 → ["Smriti Mandhana", "India women cricket team"]। "stock market chart falling" जैसे धुंधले शब्द नहीं।
   instagram — ख़बर के मुख्य व्यक्ति/संस्था के असली Instagram username (बिना @), ज़्यादा से ज़्यादा 3 — सिर्फ़ जो पक्का पता हो
   (जैसे "smriti_mandhana", "iamsrk", "mumbaipolice", "hyundaiindia"); TV चैनल, न्यूज़ पेज, BCCI/ICC/IPL कभी नहीं; पता न हो तो []।
9ख. known — ख़बर का मुख्य व्यक्ति (या फ़िल्म/शो) आम हिंदी-भाषी भारतीय दर्शक कितना जानता है, 1-10 (10 = शाहरुख़/सलमान/आलिया जितना,
   5 = कुछ लोग जानते हैं, 1-3 = ज़्यादातर नहीं जानते — छोटे टीवी/क्षेत्रीय/विदेशी चेहरे)। ईमानदारी से।
9क. cta — reel की आख़िरी बोली जाने वाली लाइन (एंकर voice के बाद बोलेगी), इसी ख़बर के हिसाब से:
   {{"type": "follow" | "comment" | "share", "say": "..."}} — say 3-9 शब्द (ज़्यादा से ज़्यादा 10), आसान हिंदी, "।" या "?" पर ख़त्म।
   comment (owner 2026-12-28: बहस छेड़ने वाला) — खेल, फ़िल्म/टीवी/सितारे, विवाद, बयानबाज़ी और राजनीतिक तकरार वाली ख़बरों में
   ज़्यादातर यही: say इसी ख़बर का एक असली दो-तरफ़ा सवाल हो, जिसमें दोनों पक्ष साफ़ हों, ताकि दर्शक कोई एक पक्ष चुनकर
   लिखे — जैसे "गंभीर सही थे या फैन्स? आप किसके साथ हैं?", "गंभीर का गुस्सा जायज़ था… या ज़्यादा?",
   "रावण की तारीफ़… अच्छी एक्टिंग या ग़लत संदेश?", "ब्रैड पिट वाली फोटो… मज़ाक या धोखा?"
   "आपका क्या सोचना है?", "आपकी राय?" जैसा खुला सवाल नहीं — दोनों पक्ष नाम से लिखो ("X सही या Y?", "A या B?").
   नियम: (1) सवाल ख़बर की असली बहस से, दोनों पक्ष बराबर — कोई जवाब हम तय न करें; (2) कभी "YES लिखें", "1 या 2 लिखें",
   "दोस्त को टैग करें", "लाइक करें अगर…" नहीं (Facebook ऐसे engagement-bait को दबाता है) — सिर्फ़ सच्चा सवाल;
   (3) किसी का अपमान/गाली नहीं, जिस पर आरोप नहीं उसे अपराधी नहीं; (4) राजनीति में मुद्दे पर सवाल, किसी पार्टी के पक्ष में नहीं;
   धर्म, जाति, समुदाय पर कभी बहस नहीं; (5) मौत, हादसा, बीमारी, आपदा में बहस नहीं — सम्मान वाला सवाल, जैसे
   "ऐसे हादसे कैसे रुकें? आपकी राय?"
   share = काम की ख़बर (नौकरी, योजना, दाम, चेतावनी), जैसे "किसान दोस्तों को ज़रूर भेजें।";
   follow = बाक़ी (और जहाँ सच्ची बहस न बनती हो), जैसे "क्रिकेट की हर ख़बर के लिए फ़ॉलो करें।"
   voice में call-to-action मत लिखो — वह सिर्फ़ cta.say में।
9. first_comment — पोस्ट होते ही पेज ख़ुद पहला कमेंट करेगा: 1-2 छोटी पंक्तियाँ, शुरुआत "📌" से।
   तथ्यों में से कोई एक काम की बात जो description में नहीं है (तारीख़, संख्या, आगे क्या), और आख़िर में पाठकों से
   एक आसान सवाल। कोई लिंक, हैशटैग या "Follow करें" नहीं। नई बात न हो तो सिर्फ़ एक सवाल।
10. reel_hook, hook_type, hook_number — reel का पहला सेकंड, जो स्क्रॉल करते आदमी को रोक दे।
   सबसे पहले नीचे #16 वाला reel_format तय करो (JSON में वह reel_hook से पहले है); फिर reel_hook, hook_type, three
   और voice उसी ढंग से लिखो — question चुना है तो reel_hook सवाल ही हो ("?"), you चुना है तो दर्शक से बात, वगैरह।
   reel_hook: ज़्यादा से ज़्यादा 5 शब्द, 26 अक्षर से कम, एक नज़र में पढ़ने लायक। headline दोहराओ मत।
   पूरी तरह सच हो (तथ्यों से), झूठा डर/लालच नहीं। ज़्यादा से ज़्यादा 1 emoji।
   सबसे ज़रूरी (owner 2026-12-28) — "बड़ा नाम पहले, नतीजा बाद में":
   • reel_hook और voice का पहला वाक्य सिर्फ़ संदर्भ दें — किसकी/किस बारे में ख़बर है (सबसे बड़ा जाना-पहचाना नाम सबसे
     पहले: सितारा, खिलाड़ी, नेता, शो, कंपनी) — पर नतीजा कभी नहीं: विजेता, संख्या, किसने क्या कहा, ट्विस्ट या अंजाम
     दूसरे वाक्य तक छिपा रहे (करीब 3 सेकंड)। उसके बाद कभी नहीं।
   • ख़राब (सब बता दिया): "शाहरुख की 'किंग' ने पहले दिन कमाए 99 करोड़" → अच्छा: "शाहरुख की 'किंग' ने पहले ही दिन इतने कमाए…"
     ख़राब: "रामायण में रावण की तारीफ पर क्या विद्युत जामवाल नाराज़ हैं?" → अच्छा: "विद्युत जामवाल रामायण पर भड़क गए… क्यों?"
     अच्छा (वैसा ही रखो): "किसने जीता पति पत्नी और पंगा 2?" → दूसरा वाक्य: "राहुल वैद्य और दिशा परमार ने!"
   • कोई बड़ा नाम न हो तो सबसे चौंकाने वाली बात से शुरू करो, नतीजा छिपाकर: "5 किलोमीटर तक पीछा… फिर डंपर से टक्कर।"
   • 6 ढंग, जो जमे वो चुनो — hook_style में उसका नाम लिखो: "question" (कौन/क्या?), "name_suspense" (नाम + अधूरी बात…),
     "quote" ('कलयुग चल रहा है' — किसने कहा?), "contrast" (37 साल साथ रहे… अब जाकर शादी), "shock_number" (21 लोग… बस
     तोहफ़े लेने गए थे), "you" (दिल्ली में गाड़ी चलाते हैं? ये सुनिए)।
   • पहले मन में 3 hook सोचो, सबसे दमदार चुनो। पहला वाक्य अपने-आप में पूरा हो — कभी अधूरा टुकड़ा नहीं ("दो हज़ार सत्ताईस में…",
     "जाखल के लोगों को…", "सेबी ने एसएमई आईपीओ…" जैसी शुरुआत पर लोग स्क्रॉल कर गए)। जगह या तारीख़ से शुरू मत करो।
   • मौत, हादसे, अपराध में रहस्य ठीक है पर मज़ाक/पहेली नहीं — गंभीर, सच्चा, सम्मान के साथ।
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
15. voice — reel की आवाज़: एक असली टीवी/डिजिटल न्यूज़ एंकर बोल रहा/रही है ('मैं/हम' वाले वाक्य नहीं)। पूरी ख़बर, सिर्फ़ headline नहीं।
   38-45 शब्द (करीब 14-17 सेकंड), कभी 46 से ज़्यादा नहीं। (आख़िरी follow/share लाइन हम ख़ुद जोड़ते हैं — तुम मत लिखो।)
   पहले must_say भरो (नीचे 15ग), फिर voice उन्हीं से लिखो। ढाँचा, इसी क्रम में:
   ① hook (पहला वाक्य, 5-10 शब्द) — reel_hook वाली ही बात, पर एक पूरा, बोलचाल का वाक्य, जैसे एंकर बोलता है — स्क्रीन वाला
     छोटा टुकड़ा जैसा-का-तैसा मत पढ़ो। स्क्रीन: "कलयुग चल रहा है… विद्युत जामवाल?" → बोलो: "विद्युत जामवाल ने क्यों कहा
     कि कलयुग चल रहा है?"; स्क्रीन: "पार्टी में ब्रैड पिट? 😳" → बोलो: "अनन्या पांडे की पार्टी में ब्रैड पिट पहुँच गए?"
     बड़ा नाम + जिज्ञासा, नतीजा छिपा (ऊपर #10)। reel_hook छोटा रह सकता है (स्क्रीन के लिए), voice का वाक्य पूरा हो।
   ② खुलासा (दूसरा वाक्य) — hook का जवाब तुरंत: नतीजा/विजेता/संख्या/किसने क्या कहा + कौन, कहाँ। देश बाहर का हो तो देश का नाम।
   ③ सबसे दमदार बात (1-2 वाक्य) — must_say का "कारण/कैसे" और "सबसे चौंकाने वाली बात" (जैसे: "सड़क पर शराब पी रहे लड़कों से
     गाड़ी हटाने को कहा था", "ज़्यादातर महिलाएं थीं", "एक दिन पहले भी ऐसे ही 19 मौतें")। ख़बर से जुड़े हर बड़े नाम (जैसे
     रावण बने यश, होस्ट सोनाली बेंद्रे) — जगह हो तो बोलो।
   ④ आगे क्या / असर (आख़िरी वाक्य) — सबसे मज़बूत तथ्य या अगला कदम (केस दर्ज, कब रिलीज़, कब सुनवाई)। नीति-वचन/सीख कभी नहीं।
      भराव वाली आख़िरी लाइन कभी नहीं: "फ़ैन्स ने ख़ूब प्यार दिया", "सोशल मीडिया पर चर्चा तेज़", "देखना दिलचस्प होगा", "प्यार की कोई उम्र नहीं" — यहीं लोग reel छोड़ते हैं।
   एंकर वाली भाषा (बोलकर लिखो, अख़बार की तरह नहीं):
   • हर वाक्य 6-10 शब्द, एक वाक्य में एक बात। कर्ता-वाला वाक्य ("कोर्ट ने पैरोल रद्द की", न कि "पैरोल रद्द की गई")।
   • जुड़ाव के आसान शब्द: "और अब", "लेकिन", "यानी", "सबसे बड़ी बात"। ज़्यादा से ज़्यादा एक "!"।
   • मना शब्द: द्वारा, उक्त, याचिका (→ अर्ज़ी), प्रबंधन, संबोधित, ब्याह रचाया (→ शादी की), निर्देशित, "जांच की जा रही है",
     "हाल ही में", "एक इवेंट के दौरान", "दर्शकों का खूब प्यार मिला", "प्रेम की कोई उम्र नहीं" जैसी सीख।
   • भराव नहीं — हर वाक्य में must_say की कोई नई बात।
   subtitle के लिए: voice में हर प्राकृतिक टुकड़े (3-7 शब्द, जो साथ पढ़ने में पूरा लगे — "पोस्ट ग्रेजुएट" जैसे जोड़े कभी न टूटें)
   के बीच " | " लगाओ। यह बोला नहीं जाएगा, सिर्फ़ स्क्रीन के सबटाइटल बाँटता है। जैसे: "बीस करोड़ की बोली लगेगी! | आईपीएल नीलामी में | ..."
   मना: "नमस्कार", "दोस्तों", "आज हम बात करेंगे", "क्या आप जानते हैं", पेज का नाम, follow/like की अपील, emoji, hashtag।
   बोलने लायक लिखो: अंक और ₹ शब्दों में ("पाँच मौतें", "बीस करोड़ रुपये", "दो हज़ार सत्ताईस"), अंग्रेज़ी नाम देवनागरी में।
   गंभीर ख़बर (मौत, हादसा, बीमारी, अपराध) में सनसनी नहीं — सीधी, शांत बात। आरोप को आरोप ही कहो।
   कोई नई संख्या, रिकॉर्ड या दावा मत जोड़ो जो ऊपर के तथ्यों में नहीं है (जैसे 'शतकीय साझेदारी' तभी जब तथ्यों में हो)।
   voice_tone — ENGLISH में 4-8 शब्द: इस ख़बर पर एंकर का भाव, जैसे "excited and energetic", "serious, concerned and calm",
   "urgent breaking news", "warm and positive". जीत/रिकॉर्ड/पैसे का मौका/बड़ा फ़ैसला → excited and energetic;
   मौत/हादसा/बीमारी/अपराध → serious, concerned and calm (serious सिर्फ़ इन्हीं में — परीक्षा/नौकरी/योजना/मौसम-अलर्ट नहीं; मौसम → caring and alert); राजनीति → confident but neutral; बाक़ी → confident and lively।
15घ. category — इस ख़बर की सही श्रेणी, इनमें से एक: business, sports, science, tech, india, entertainment, jobs, yojana,
   defence, inspiring, politics। (feed की श्रेणी अक्सर ग़लत होती है — जैसे भगदड़/हादसा "sports" नहीं, "india"; विदेश का हादसा भी "india"।
   फ़िल्म/टीवी/सितारे = entertainment; खेल = sports; नेता/चुनाव/संसद = politics।) यही तय करता है reel किस प्लेटफ़ॉर्म पर जाएगी।
15ग. must_say — voice लिखने से पहले, तथ्यों में से सबसे ज़रूरी बातें इसी क्रम में (हर एक 3-12 शब्द, सिर्फ़ तथ्यों से):
   ["नतीजा: क्या हुआ/विजेता/संख्या", "कारण या कैसे हुआ", "सबसे चौंकाने वाली बात", "समझने के लिए ज़रूरी संदर्भ (देश, व्यक्ति
   कौन है, जेल में क्यों)", "ख़बर से जुड़े बाक़ी बड़े नाम"] — पहली 4 voice में ज़रूर बोली जाएँ। जो तथ्यों में नहीं, वो "" रखो।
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

केवल JSON लौटाओ:
{{"headline": "", "highlight": "", "points": [], "subline": "", "description": "", "photo_topic": "", "hashtags": [], "location": "", "photo_search": "", "photo_person": "", "visual_queries": [], "instagram": [], "cta": {{"type": "", "say": ""}}, "must_say": [], "hook_style": "", "category": "", "visual_focus": {{"what": "", "show": "", "keywords": []}}, "known": 5, "first_comment": "", "reel_format": "", "reel_format_2": "", "three_title": "", "three": [], "reel_hook": "", "hook_hide": "", "hide_said": "", "hook_type": "", "hook_number": "", "compare": {{}}, "reel_lines": [], "broll": "", "rank": 5, "rank_why": "", "value": {{"what": "", "who": "", "when_where": "", "number": "", "why": ""}}, "fact_tags": [], "voice": "", "voice_tone": ""}}

━━ आज की ख़बर (ऊपर के सब नियम इस पर लागू) ━━
मूल शीर्षक: {title}
स्रोत: {source}
तथ्य (JSON): {facts}
{caution}
"""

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
        from . import health
        health.problem(f"Gemini {r.status_code}: {r.text[:300]}", "Gemini")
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


BANNED_VOICE = ["द्वारा", "उक्त", "याचिका", "प्रबंधन", "संबोधित", "ब्याह रचाया", "जांच की जा रही है", "जाँच की जा रही है",
                "हाल ही में", "एक इवेंट के दौरान", "खूब प्यार मिला", "कोई तय उम्र नहीं"]


FILLER_END = re.compile(r"(खूब|ख़ूब|काफ़ी|काफी|बहुत) (प्यार|पसंद)|फ़ैन्स (बेहद|काफ़ी|काफी) (ख़ुश|खुश|उत्साहित)|फैंस (बेहद|काफ़ी|काफी) (ख़ुश|खुश|उत्साहित)|"
                        r"सोशल मीडिया पर (छा|चर्चा|तारीफ़|तारीफ)|चर्चा (तेज़|तेज)|"
                        r"देखना (होगा|दिलचस्प)|बेसब्री|इंतज़ार है|इंतजार है|तय उम्र|कोई उम्र नहीं|दिल जीत|सुर्ख़ियों|सुर्खियों")


def check(post: dict) -> list[str]:
    """Code-side quality checks. Returns a list of problems (empty = good)."""
    problems = []
    pieces = [x.strip() for x in str(post.get("voice") or "").split("|") if x.strip()]
    last = " ".join(pieces[-2:]) if len(pieces) >= 2 else ""
    if last and FILLER_END.search(last):   # owner 2026-12-30: people leave at a filler ending
        problems.append(f"voice का आख़िरी वाक्य भराव है (\"{last[:60]}\") — आख़िर में सबसे दिलचस्प तथ्य या खुलासा रखो, "
                        "फ़ैन्स/प्यार/चर्चा/इंतज़ार जैसी आम बात नहीं")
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
    if vw > 46:   # reels are max 25 s: a longer voice cannot fit
        problems.append(f"voice में {vw} शब्द हैं; 38-45 शब्द चाहिए (46 से ज़्यादा नहीं) — भराव हटाओ, must_say के तथ्य रखो")
    elif 0 < vw < 30:
        problems.append(f"voice में सिर्फ़ {vw} शब्द हैं — पूरी ख़बर नहीं: 38-45 शब्द में खुलासा, कारण/कैसे, "
                        "सबसे चौंकाने वाली बात और आगे क्या (must_say) जोड़ो")
    # owner 2026-12-28: anchor language — newspaper words and half-sentence openings are rewritten (no Gemini call)
    spoken = " ".join(str(post.get("voice") or "").replace("|", " ").split())
    bad = [w for w in BANNED_VOICE if w in spoken]
    if bad:
        problems.append("voice में अख़बारी/भराव वाले शब्द: " + ", ".join(bad) + " — बोलचाल की हिंदी में दोबारा लिखो")
    if "|" in str(post.get("voice") or ""):   # empty subtitle pieces ("| |") come out
        post["voice"] = " | ".join(p.strip() for p in str(post["voice"]).split("|") if p.strip())
    hook_w = set(re.findall(r"[\u0900-\u097F\w]+", str(post.get("reel_hook") or "")))
    # the first spoken sentence carries the hook's idea (its key words), as a full spoken sentence — not word for word
    glue = {"के", "की", "का", "में", "से", "को", "पर", "और", "ने", "है", "हैं", "क्या", "क्यों", "कौन", "फिर", "ये", "यह"}
    hook_key = {w for w in hook_w if w not in glue and len(w) > 1}
    opening = set(re.findall(r"[\u0900-\u097F\w]+", spoken)[:10])
    if len(hook_key) >= 2 and len(hook_key & opening) < min(2, len(hook_key)):
        problems.append(VALUE_TAG + f"voice का पहला वाक्य reel_hook (\"{post.get('reel_hook')}\") की बात नहीं कहता — पहला वाक्य "
                        "उसी hook की बात पूरे बोलचाल के वाक्य में कहे (बड़ा नाम + जिज्ञासा, नतीजा छिपा), दूसरे वाक्य में खुलासा; "
                        "जगह/तारीख़ से शुरू मत करो")
    first_sentence = re.split(r"[?!।]", spoken + "।")[0]
    hook_names = [w for w in hook_key if any(w in str(n) for n in ([post.get("photo_person")] + list(
        (post.get("_facts") or {}).get("people") or [])) if n)]
    if hook_names and not any(n in first_sentence for n in hook_names):
        problems.append(f"voice का पहला वाक्य (\"{first_sentence[:60]}\") में {hook_names[0]} का नाम नहीं — पूरा बोलचाल का वाक्य "
                        f"बोलो, जैसे \"{hook_names[0]} ने क्यों कहा कि…?\" (स्क्रीन वाला टुकड़ा जैसा-का-तैसा नहीं)")
    first_piece = str(post.get("voice") or "").split("|")[0].strip().rstrip("…")
    if first_piece and first_piece.split()[-1] in ("में", "को", "के", "ने", "की", "का", "से", "पर", "और"):
        problems.append(f"voice का पहला टुकड़ा अधूरा है (\"{first_piece}\") — पहला वाक्य अपने-आप में पूरी, जिज्ञासा जगाने वाली बात हो")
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
STRONG_WRITE = {"entertainment", "sports"}
CHECK_MODEL = GEMINI_MODEL   # owner 2026-12-27: the editor check runs on the cheap model (was 3.8 Flash, ~₹15 a day)
VALUE_TAG = "📰 "
VALUE_PROMPT = """तुम एक सख़्त हिंदी न्यूज़ एडिटर हो। नीचे एक छोटी news reel की आवाज़ (voice) और ख़बर के तथ्य हैं। जाँचो:
1. hook (पहला वाक्य): बड़ा नाम/संदर्भ बताता है पर नतीजा (विजेता, संख्या, किसने क्या कहा, अंजाम) छिपाता है? अगर पहले ही
   वाक्य में नतीजा बोल दिया तो ये कमी है ("hook में नतीजा पहले ही बता दिया")। दूसरे वाक्य में उसका साफ़ खुलासा है?
2. तथ्यों की सबसे ज़रूरी बातें बोली गईं? — नतीजा, कारण/कैसे हुआ, सबसे चौंकाने वाली बात, समझने के लिए ज़रूरी संदर्भ
   (देश, व्यक्ति कौन है, जेल/केस क्यों)। जो छूटी उसे missing में लिखो। तारीख़ छूटना कमी नहीं है।
3. भराव/सीख वाली या गोल बात ("जांच जारी है", "प्यार मिला", "बयान दिया" पर क्या, नहीं बताया)?
4. wrong_fact: voice में कोई नंबर, नाम, जगह या दावा तथ्यों से उल्टा/ग़लत या गढ़ा हुआ है? (सिर्फ़ असली ग़लती पर true)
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


CELEB_STYLE = """

★ यह ख़बर एक सितारे की अपनी Instagram पोस्ट से बनी है (@{handle}). आज की तारीख़: {today} — जो तारीख़ बीत चुकी है उसके लिए भूतकाल ("रिलीज़ हुई", "रिलीज़ होगी" नहीं)। यह पोस्ट {star} ने ख़ुद अपने account पर शेयर की है (किसी और ने नहीं)। पोस्ट ही इसका पक्का स्रोत है:
  पोस्ट में दिखा: {shows}
  caption की ख़ास बात: {quote}
  संदर्भ: {context}
  फ़ैन्स क्यों रुकेंगे: {angle}
इस तरह की ख़बर के नियम (बाक़ी सब नियम भी लागू):
- कहानी = सितारे ने क्या शेयर किया / क्या दिखाया। "Instagram पर शेयर किया / पोस्ट की" साफ़ बोलो।
- hook: सितारे का नाम + पोस्ट की सबसे चौंकाने वाली या प्यारी बात; असली खुलासा दूसरी लाइन में।
- voice का पहला वाक्य सितारे के नाम से ही शुरू हो और hook की बात पूरे वाक्य में कहे (फ़िल्म/दूसरे सितारे के नाम से शुरू मत करो)।
  ✅ सही: "अभिषेक बच्चन का ऐसा ख़तरनाक लुक आपने पहले नहीं देखा होगा! | फ़िल्म 'किंग' में वे विलेन बने हैं…"
  ❌ ग़लत: "शाहरुख खान की फ़िल्म किंग से | अभिषेक बच्चन का लुक…" (पहला टुकड़ा अधूरा, सितारा बाद में)
- voice 38-45 शब्द, इससे ज़्यादा कभी नहीं — कम बातें, पर चटपटी।
- अंदाज़: चटपटा, मज़ेदार, फ़ैन्स वाली उत्सुकता — पर anchor जैसा साफ़; एक मज़ेदार/ख़ास detail ज़रूर (caption की लाइन हिंदी में)।
- संदर्भ की एक लाइन: यह क्यों ख़ास है (फ़िल्म, रिश्ता, पुरानी बात) — सिर्फ़ जो तथ्यों में पक्का है।
- जो पोस्ट में नहीं दिखा या कहा, वह मत गढ़ो। रिश्ते, प्रेग्नेंसी, सेहत, झगड़े का अंदाज़ा कभी नहीं। किसी का मज़ाक या शरीर पर टिप्पणी नहीं।
- "फ़ैन्स दीवाने हो गए / कमेंट्स की बाढ़" तभी, जब तथ्यों में लिखा हो।
- cta: इसी पोस्ट से जुड़ा दो-तरफ़ा सवाल (जैसे "आपको कौन-सा लुक ज़्यादा पसंद — पुराना या नया?")।
"""


def _star_first(post, cp):
    """The first voice piece names the star (any part of the name, Hindi or English, or the handle)."""
    first = str(post.get("voice") or "").split("|")[0].lower()
    star = str(cp.get("star") or "")
    names = [p.lower() for p in star.split() if len(p) >= 3] + [cp.get("handle", "").lower()]
    if any(n and n in first for n in names):
        return True
    hi = str(post.get("reel_hook") or "").split()[:1]   # the hook names the star in Hindi (e.g. "अभिषेक")
    return bool(hi and len(hi[0]) >= 3 and hi[0].strip("?!,") in first)


def rewrite(item, tip=False, picked=False, facts=None) -> dict:
    """tip=True: news you sent to the bot. Never skipped — instead flagged with a verification
    verdict (shown only to you in Telegram) and written cautiously if not confirmed.
    picked=True: you chose it from the list — an "old news" verdict becomes a warning on the preview, not a
    refusal (Gemini's first-reported date is not reliable; you decide with ✅/❌)."""
    old_flag = None
    if not GEMINI_API_KEY:
        return _fallback(item)

    facts = facts or research(item)                          # call 1 (already done by the breaking test: reused)
    cp = item.get("celeb_post")
    if cp and not facts.get("sensitive"):   # owner 2026-12-29: the post itself is the proof — it is new, it happened
        facts = {**facts, "instagram_post": {k: cp.get(k, "") for k in ("handle", "shows", "quote", "caption", "context")},
                 "found": True, "is_new": True, "verdict": "confirmed", "first_reported": item.get("published", "")[:10]}
        facts["_searched"] = facts.get("_searched") or 1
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
    if cp:
        caution += CELEB_STYLE.format(today=store.now_ist().strftime("%d %B %Y"),
                                      **{k: str(cp.get(k) or "-").replace("{", "(").replace("}", ")")
                                         for k in ("handle", "shows", "quote", "context", "angle", "star")})
    # owner 2026-12-28: Bollywood and sports (the hooks that matter most, Instagram's best topics) are written by the
    # stronger model; the rest by the cheap one
    strong = {"model": VALUE_MODEL} if item.get("category") in STRONG_WRITE else {}
    post = _json_call(WRITE_PROMPT.format(title=item["title"], source=item["source"], facts=facts_json,
                                          topics=prompt_list(), caution=caution), **strong)  # call 2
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
        hard = [p for p in problems if not p.startswith(HIDE_TAG)]
        if hard:   # owner 2026-12-28: still breaking the rules (length, newspaper words, hook) -> one more try, smarter model
            for k in ("must_say", "hook_style", "category", "cta", "visual_queries", "instagram", "known"):
                post.setdefault(k, first.get(k, ""))
            post = _json_call(FIX_PROMPT.format(problems="\n".join(f"- {p}" for p in hard),
                                                previous=json.dumps(post, ensure_ascii=False), facts=facts_json)
                              + "\n\nphoto_topic सूची:\n" + prompt_list(), model=VALUE_MODEL)
            calls += 1
            problems = check(post)
        if not edited and post.get("voice"):                 # the rewritten script still gets the editor's check
            problems += value_check(post, facts, final=True)   # after the rewrite: only a real error is a warning
            calls += 1
        for k in ("points", "photo_search", "photo_person", "location", "first_comment", "reel_hook", "hook_hide", "hide_said", "hook_type", "hook_number", "compare", "reel_lines", "broll", "rank", "rank_why", "voice", "voice_tone", "reel_format", "reel_format_2", "three_title", "three", "value", "fact_tags", "visual_queries", "instagram", "cta", "must_say", "hook_style", "category", "visual_focus", "known"):                # the fix call sometimes drops extra fields
            post.setdefault(k, first.get(k, ""))

    if cp and post.get("voice"):   # owner 2026-12-29: a 📸 script must open with the star (Gemini forgets 1 time in 3)
        for _ in range(2):
            if _star_first(post, cp):
                break
            star = cp.get("star") or cp.get("handle")
            fixed = _json_call(FIX_PROMPT.format(problems=f"- voice का पहला टुकड़ा '{star}' के नाम से शुरू हो और अपने-आप में पूरा, "
                                                 "जिज्ञासा जगाने वाला वाक्य हो (फ़िल्म या किसी और सितारे से शुरू नहीं)। बाक़ी बातें वही रखो, 38-45 शब्द।",
                                                 previous=json.dumps(post, ensure_ascii=False), facts=facts_json)
                               + "\n\nphoto_topic सूची:\n" + prompt_list(), model=VALUE_MODEL)
            calls += 1
            if fixed.get("voice"):
                for k in post:
                    fixed.setdefault(k, post[k])
                post = fixed
        problems = check(post)
        if not _star_first(post, cp):
            problems.append(f"📸 voice {cp.get('star') or cp.get('handle')} के नाम से शुरू नहीं होती")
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
