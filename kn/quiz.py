"""'आज का सवाल' — one fun question a day (posted at QUIZ_SLOT_IST), answer revealed in the next day's question.

Questions must read like a friend asking in a WhatsApp group, not like an AI quiz. Every factual answer is
checked with Google search before it reaches you; a question that fails the check is thrown away.
"""

import ast
import json
import operator
import re

from . import store, usage
from .config import QUIZ_CHECK_MODEL, QUIZ_CHECK_PRICE
from .rewrite import _call, _json

# rotated by day: (key, card emoji, what kind of question, hashtags)
TYPES = [
    ("daam", "📻", "रोज़मर्रा की आसान बातें — पैसे, नोट-सिक्के, घर की चीज़ें, खाना, त्योहार; ऐसी बात जो हर घर में पता हो (किसी चीज़ का पुराना दाम/वज़न या विज्ञापन के नारे नहीं)",
     ["#Nostalgia", "#90sKids", "#पुरानीयादें"]),
    ("paheli", "🧠", "देसी पहेली / दिमाग़ी सवाल — शब्दों का खेल या चालाकी वाला जवाब, जैसे दादी-नानी पूछती थीं",
     ["#Paheli", "#पहेली", "#DimaagLagao"]),
    ("bharat", "🗺️", "भारत या उत्तर प्रदेश की मज़ेदार असली बात — रेलवे, स्टेशन, शहरों के नाम, मशहूर खाने, नोट-सिक्के, "
     "अनोखी जगहें", ["#IndiaFacts", "#भारत", "#GK"]),
    ("cricket", "🏏", "क्रिकेट का आसान सवाल — बड़े खिलाड़ी, नियम, जर्सी नंबर, IPL टीमें; जो हर आम फ़ैन जानता हो (पुराने मैच के आंकड़े नहीं)",
     ["#Cricket", "#क्रिकेट", "#TeamIndia"]),
    ("bachpan", "🎒", "बचपन/स्कूल/घर की देसी यादें — टीवी शो, खेल, स्कूल की चीज़ें, विज्ञापन; ऐसा सवाल जिसका एक पक्का जवाब हो",
     ["#Bachpan", "#बचपन", "#90sKids"]),
    ("ganit", "🔢", "आसान दिखने वाला पर चकमा देने वाला हिसाब — BODMAS/गुणा-भाग का ऐसा सवाल जो बच्चों वाला लगे पर ज़्यादातर लोग "
     "जल्दी में ग़लत जवाब दें और कमेंट में बहस करें (जैसे 6 + 6 × 0 + 6 = ?)। सिर्फ़ +, −, ×, ÷ और कोष्ठक, गुणा हमेशा × से "
     "लिखो (2(3) जैसा कभी नहीं), जवाब पूरी संख्या। विकल्पों में वो ग़लत जवाब रखो जो लोग अक्सर निकालते हैं",
     ["#MathsPuzzle", "#BODMAS", "#दिमागलगाओ"]),
]

PROMPT = """तुम एक Facebook पेज के लिए रोज़ का एक मज़ेदार सवाल लिखते हो। पढ़ने वाले उत्तर प्रदेश, बिहार, MP के आम लोग हैं।
आज का सवाल इस तरह का हो: {kind}

सबसे ज़रूरी — सवाल आसान हो:
- छोटा सवाल: एक लाइन, 60 अक्षर से कम, 8-12 शब्द। पढ़ते ही समझ आ जाए, दोबारा पढ़ना न पड़े।
- ऐसा कि 12 साल का बच्चा भी जवाब दे सके और दादा जी भी — रोज़मर्रा की चीज़ें, घर, खाना, स्कूल, क्रिकेट के बड़े नाम।
- विकल्प 1-3 शब्द के, एकदम साफ़ अलग-अलग। मुश्किल नाम, पुराने विज्ञापन, ब्रांड के नारे, तारीख़ें, आंकड़े — नहीं।
- मज़ा "चकमे" से आए (जल्दी में ग़लत जवाब निकल जाए), मुश्किल जानकारी से नहीं। सबसे अच्छा सवाल वो जिसमें
  आधे लोग जल्दी में ग़लत विकल्प चुन लें (जैसे "पहली मेट्रो किस शहर में चली?" — ज़्यादातर दिल्ली बोलेंगे, सही कोलकाता)।
- बेवकूफ़ी जितना आसान भी नहीं (जैसे "साइकिल में कितने टायर", "गाय कितने पैर") — उसमें कोई बहस नहीं होती।
- घिसे-पिटे WhatsApp वाले ट्रिक सवाल/चुटकुले कभी नहीं (जैसे "हफ़्ते में कौन सा दिन दो बार आता है", "वो क्या है जो जितना
  सूखता है उतना गीला होता है") — सबने सुने हैं, बेकार लगते हैं। सवाल ताज़ा लगे।
  ऐसे आसान: "क्रिकेट टीम में कितने खिलाड़ी खेलते हैं?", "इंद्रधनुष में कितने रंग होते हैं?", "₹500 के नोट पर किसकी फोटो है?"

अंदाज़:
- ऐसे लिखो जैसे कोई दोस्त WhatsApp ग्रुप या चाय की दुकान पर पूछ रहा हो। बोलचाल की हिंदी, आम अंग्रेज़ी शब्द चलेंगे
  (टॉफी, स्कूल, रिचार्ज, टिकट)। छोटा, सीधा, थोड़ा शरारती।
- सवाल पढ़ते ही लोगों को लगे "अरे, ये तो पता है!" या "रुको, सोचने दो…" — इतना आसान कि आम आदमी जवाब दे सके,
  इतना मज़ेदार कि कमेंट करने का मन करे।
- ये शब्द/ढंग कभी नहीं: "क्या आप जानते हैं", "आइए जानते हैं", "रोचक", "दिलचस्प", "तथ्य", "ज्ञान", "क्विज़", "परखें",
  "चुनौती", "बुद्धिमत्ता", "प्रश्न", "निम्नलिखित", "उपरोक्त", "सही उत्तर चुनें", "!!!"। किताबी/शुद्ध हिंदी नहीं।
- सवाल में ज़्यादा से ज़्यादा 1 emoji। विकल्प और जवाब हिंदी में (नाम/ब्रांड चाहें तो अंग्रेज़ी अक्षरों में)।
- गाली, अश्लील या सड़कछाप शब्द (जैसे लौंडा) कभी नहीं — विकल्पों में भी नहीं।
- विकल्पों में सिर्फ़ एक ही सही हो। किसी के कई निकनेम/नाम हों तो बाक़ी सही नाम विकल्पों में मत डालो।
- स्कूल की किताब वाला GK कभी नहीं (सबसे लंबी नदी, राजधानी, राष्ट्रीय पक्षी/पशु, पहला प्रधानमंत्री) — बहुत बोरिंग है।
  ऐसी बात पूछो जो लोग आपस में मज़े से चर्चा करें।
- राजनीति, धर्म, जाति, किसी इलाक़े/लोगों का मज़ाक, दुखद घटनाएँ — कभी नहीं।
- जवाब एकदम पक्का और सिर्फ़ एक हो — ऐसी बात जो किताब/Wikipedia में साफ़ लिखी हो। आज के दाम/आज की बात पूछो तो सिर्फ़
  वही जो आज भी सच है। शक हो तो वह सवाल मत लो।
- राय वाले सवाल कभी नहीं: "सबसे मशहूर", "सबसे अच्छा", "सबसे स्वादिष्ट", "सबसे पसंदीदा" — इनका कोई एक पक्का जवाब नहीं होता।
  "सबसे लंबा/ऊँचा/पहला/सबसे छोटा नाम" जैसे नापे जा सकने वाले सवाल ठीक हैं।

अच्छे उदाहरण (ढंग देखो, यही सवाल दोबारा मत लिखना):
- "2000 में भी ₹1 की थी, आज भी ₹1 की है… बताओ कौन सी चीज़? 😄"
- "भारत का वो स्टेशन कौन सा है जहाँ जाने के लिए वीज़ा लगता है?"
- "सचिन ने अपना 100वाँ शतक किस टीम के ख़िलाफ़ मारा था?"
बुरे उदाहरण (AI जैसे — ऐसे कभी नहीं):
- "क्या आप जानते हैं भारत का राष्ट्रीय पक्षी कौन सा है? अपनी बुद्धिमत्ता परखें!"
- "आज का रोचक प्रश्न: निम्नलिखित में से कौन सा सही है?"

{retry}ये सवाल पहले पूछे जा चुके हैं — इनसे मिलता-जुलता मत पूछो:
{past}

5 अलग-अलग सवाल लिखो (सबसे अच्छा पहले)। हर सवाल का जवाब ऐसा हो जिसे तुम पक्के तौर पर जानते हो।
सिर्फ़ यह JSON लौटाओ: {{"items": [5 ऐसे objects]}}, हर object:
{{"question": "फोटो पर छपने वाला सवाल, 90 अक्षर से कम",
  "options": ["4 छोटे विकल्प (हर एक 20 अक्षर से कम), गलत विकल्प भी सुनने में सही लगें — {opt_rule}"],
  "hook": "कैप्शन की पहली लाइन, एक छोटी बोलचाल वाली बात जो सवाल की तरफ़ ले जाए (60 अक्षर से कम, जैसे 'आज देखते हैं 90s वाले कितने तेज़ हैं 😄')",
  "expr": "सिर्फ़ हिसाब वाले सवाल में: वही हिसाब Python रूप में (× की जगह *, ÷ की जगह /, जैसे 6 + 6*0 + 6); बाक़ी सवालों में \"\"",
  "answer": "सही जवाब, छोटा (विकल्प हों तो विकल्प के शब्द बिल्कुल वैसे ही)",
  "explain": "जवाब के साथ एक लाइन की बोलचाल वाली असली जानकारी (120 अक्षर से कम)"}}"""

CHECK = """इस सवाल और जवाब को Google से जाँचो।
सवाल: {question}
विकल्प: {options}
दिया गया जवाब: {answer}
साथ की जानकारी: {explain}

देखो: (1) क्या जवाब आज की तारीख़ में सच है, (2) क्या सवाल का सिर्फ़ यही एक सही जवाब है — हर विकल्प अलग से जाँचो, कोई दूसरा विकल्प भी
सही तो नहीं बैठता (जैसे किसी के कई निकनेम), (3) क्या "साथ की जानकारी" सच है, (4) क्या सवाल अच्छा और आसान है: घिसा-पिटा पुराना ट्रिक/चुटकुला न हो, इतना बचकाना-आसान न हो कि कोई ग़लत ही न बोले, एक बार पढ़कर समझ आए, आम आदमी (बच्चा भी) जवाब दे सके, मुश्किल नाम/तारीख़/पुराने विज्ञापन वाला न हो, जवाब सवाल में ही न छुपा हो
या उसके शब्दों से अंदाज़ा न लग जाए, बेतुका या अटपटा न लगे, स्कूल की किताब वाला बोरिंग GK न हो, और पढ़कर लगे कि किसी इंसान ने मज़े से पूछा है (AI जैसा नहीं)।
(5) कोई गाली/अश्लील/सड़कछाप शब्द तो नहीं। इनमें से कोई भी बात ग़लत हो या शक हो तो OK: no।
ठीक इसी रूप में जवाब दो:
OK: yes या no
WHY: एक लाइन में कारण"""

# playful challenge under the question (card + caption), rotated daily. Tempting, never insulting, and never
# "comment/like/share karo" (Facebook cuts reach for that).
CHALLENGES = [
    "दिमाग़ वाले ही बता पाएँगे 😎",
    "जल्दबाज़ी मत करना, ध्यान से सोचो 😉",
    "देखते हैं कौन पहली बार में सही बताता है 🏆",
    "बच्चों वाला सवाल है… फिर भी बड़े-बड़े अटक जाते हैं 😄",
    "सोचो, फिर बताओ… जवाब इतना आसान भी नहीं 🤓",
    "दोस्तों से पहले जवाब देकर दिखाओ 💪",
    "Google किए बिना बताओ तो मानें 😄",
    "पक्का पता है? तो बताओ ज़रा 😏",
    "ध्यान से… इसमें एक छोटा सा पेंच है 🤔",
    "आज देखते हैं किसका दिमाग़ सबसे तेज़ चलता है ⚡",
    "जो सही बताएगा, वही आज का चैंपियन 🏆",
    "पहली नज़र में जो जवाब आया, वो शायद ग़लत है 😉",
]


def challenge_for(day):
    return CHALLENGES[(day.timetuple().tm_yday * 5) % len(CHALLENGES)]


BANNED = ["चाय की चुस्की", "क्या आप जानते", "आइए जानते", "रोचक", "दिलचस्प", "तथ्य", "क्विज़", "क्विज", "परखें", "बुद्धिमत्ता",
          "निम्नलिखित", "उपरोक्त", "प्रश्न", "!!"]


def _past():
    return store.load("quiz_log", [])


def kind_for(day):
    return TYPES[day.timetuple().tm_yday % len(TYPES)]


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _calc(expr: str):
    """Safe arithmetic: numbers, + - * / and brackets only."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        raise ValueError("not plain arithmetic")
    return ev(ast.parse(expr.replace("×", "*").replace("÷", "/").replace("−", "-"), mode="eval"))


def _problems(q, key=""):
    out = []
    if key == "ganit":   # the computer, not Gemini, decides the right answer
        try:
            val = _calc(q.get("expr", ""))
            nums_q = re.findall(r"\d+", q.get("question", ""))
            if val != int(val):
                out.append("जवाब पूरी संख्या नहीं है")
            elif re.sub(r"[^\d-]", "", str(q.get("answer", ""))) != str(int(val)):
                out.append(f"answer ग़लत है — सही हिसाब {int(val)} आता है")
            elif sorted(re.findall(r"\d+", q["expr"])) != sorted(nums_q):
                out.append("question और expr में अलग संख्याएँ हैं")
        except Exception as e:
            out.append(f"expr ठीक नहीं ({e})")
    text = " ".join([q.get("question", ""), q.get("hook", ""), q.get("explain", "")] + list(q.get("options") or []))
    out += [f"'{w}' शब्द मना है" for w in BANNED if w in text]
    if not (8 <= len(q.get("question", "")) <= 75):
        out.append("question 70 अक्षर से कम होना चाहिए (छोटा, आसान)")
    opts = q.get("options") or []
    if opts and (len(opts) != 4 or any(len(o) > 18 for o in opts)):
        out.append("options ठीक 4 और हर एक 20 अक्षर से कम")
    if opts and q.get("answer") not in opts:
        out.append("answer बिल्कुल किसी एक विकल्प जैसा होना चाहिए")
    if re.search(r"[Ͱ-ࣿ]", text + q.get("answer", "")):
        out.append("हिंदी/अंग्रेज़ी के अलावा किसी और लिपि के अक्षर आ गए")
    if not q.get("answer"):
        out.append("answer खाली है")
    return out


def _items(text):
    """The {"items": [...]} object from Gemini's reply (search replies can have extra text around it)."""
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M)
    start = text.find("{")
    if start < 0:
        raise ValueError(f"no JSON: {text[:150]}")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj.get("items") or [obj]


FALLBACK = ["paheli", "ganit"]   # always checkable: if today's type has no question with a sure answer


def make(day) -> dict | None:
    """Today's type first; if nothing passes, a riddle, then a maths question."""
    first = kind_for(day)
    for t in [first] + [t for t in TYPES if t[0] in FALLBACK and t[0] != first[0]]:
        if t is not first:
            print(f"  quiz: trying a '{t[0]}' question instead")
        q = _make_type(day, t, rounds=2 if t is first else 1)
        if q:
            return q
    return None


def _make_type(day, typ, rounds=2, checks_per_round=3) -> dict | None:
    """One checked question of one type, or None. Each round Gemini writes 5 candidates; each candidate goes
    through the word rules and then the Google fact + taste check; the first one that passes wins."""
    key, emoji, kind, tags = typ
    past = "\n".join(f"- {p['q']}" for p in _past()[-60:]) or "- (अभी कोई नहीं)"
    opt_rule = "पहेली है, इसलिए [] छोड़ दो" if key == "paheli" else "इस सवाल में ज़रूर दो, लोग बस A/B/C/D लिख सकें"
    retry = ""
    for rnd in range(rounds):
        try:
            # facts: let Gemini search while writing, so it starts from something true
            cands = _items(_call(PROMPT.format(kind=kind, past=past, retry=retry, opt_rule=opt_rule),
                                 grounding=key != "paheli", json_mode=key == "paheli", kind="quiz"))
        except Exception as e:
            print(f"  quiz round {rnd + 1} failed: {e}")
            continue
        failed, checked = [], 0
        for q in cands:
            if not isinstance(q, dict):
                continue
            q["options"] = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
            q = {k: (v.strip() if isinstance(v, str) else v) for k, v in q.items()}
            bad = _problems(q, key)
            if bad:
                print(f"  quiz: rules — {'; '.join(bad)}")
                failed.append(f"\"{q.get('question', '')}\": {'; '.join(bad)}")
                continue
            if checked >= checks_per_round:
                break
            checked += 1
            try:
                verdict = _call(CHECK.format(question=q["question"], options=", ".join(q["options"]) or "-",
                                             answer=q["answer"], explain=q.get("explain", "")),
                                grounding=key != "paheli", json_mode=False, kind="quiz",
                                model=QUIZ_CHECK_MODEL, price=QUIZ_CHECK_PRICE)
            except Exception as e:
                print(f"  quiz check failed: {e}")
                continue
            ok = re.search(r"OK:\s*(yes|no)", verdict, re.I)
            why = (re.search(r"WHY:\s*(.+)", verdict) or [None, ""])[1].strip()
            if ok and ok.group(1).lower() == "yes":
                q.update(kind=key, emoji=emoji, hashtags=tags, check=why, challenge=challenge_for(day))
                return q
            print(f"  quiz: check — {q['question'][:50]} ({why[:90]})")
            failed.append(f"\"{q['question']}\": {why[:160]}")
        retry = ("पिछली बार ये सवाल रद्द हुए — ऐसी ग़लतियों से बचो, बिल्कुल नए सवाल लिखो:\n"
                 + "\n".join(f"- {f}" for f in failed[:5]) + "\n\n")
    return None


def remember(q, day):
    log = _past()
    log.append({"day": day.strftime("%Y-%m-%d"), "q": q["question"], "a": q["answer"]})
    store.save("quiz_log", log[-300:])


def last_posted(queue):
    """The latest quiz that went to Facebook (its answer is revealed in the next quiz)."""
    done = [e for e in queue if str(e["id"]).startswith("q") and e.get("status") == "posted" and e.get("quiz")]
    return max(done, key=lambda e: e.get("posted") or "", default=None)


def caption(q, prev=None) -> str:
    letters = "ABCD"
    parts = ["❓ आज का सवाल", "", q.get("hook", ""), "", q["question"]]
    if q.get("options"):
        parts += [f"{letters[i]}) {o}" for i, o in enumerate(q["options"])]
    parts += ["", q.get("challenge") or "आपका जवाब? 🤔", "सही जवाब कल बताएँगे।"]
    if prev:
        pq = prev["quiz"]
        parts += ["", f"✅ कल के सवाल का जवाब: {pq['answer']}", pq.get("explain", "")]
    parts += ["", "ऐसे ही मज़ेदार सवालों के लिए पेज को Follow करें 🔔", "",
              " ".join(q["hashtags"] + ["#आजकासवाल", "#ख़बरएकनज़र", "#खबरएकनजर"])]
    return "\n".join(p for i, p in enumerate(parts) if p or (i and parts[i - 1])).strip()


__all__ = ["make", "remember", "last_posted", "caption", "kind_for", "usage"]
