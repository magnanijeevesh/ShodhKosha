"""The languages a long summary can be written in, with its section headings."""

from __future__ import annotations

from dataclasses import dataclass

HINGLISH = "hinglish"
ENGLISH = "english"


@dataclass(frozen=True)
class SummaryLanguage:
    name: str  # shown in the menu
    english_name: str  # used when asking the model
    headings: tuple[str, str, str, str, str, str, str]
    is_dense: bool = False  # the script needs more tokens for the same text


SUMMARY_LANGUAGES: dict[str, SummaryLanguage] = {
    HINGLISH: SummaryLanguage("Hinglish", "Hinglish", (
        "Ek nazar mein", "Background aur research gap", "Method: kya aur kaise kiya",
        "Results: numbers ke saath", "Science ki gehrai: results ka matlab",
        "Limitations aur critical view", "Key terms aur takeaways",
    )),
    ENGLISH: SummaryLanguage("English", "English", (
        "At a glance", "Background and research gap", "Method: what was done and how",
        "Results, with numbers", "The science behind the results",
        "Limitations and critical view", "Key terms and takeaways",
    )),
    "hindi": SummaryLanguage("हिन्दी (Hindi)", "Hindi in Devanagari script", (
        "एक नज़र में", "पृष्ठभूमि और शोध का अंतराल", "विधि: क्या और कैसे किया गया",
        "परिणाम, संख्याओं के साथ", "परिणामों के पीछे का विज्ञान",
        "सीमाएँ और आलोचनात्मक दृष्टि", "मुख्य शब्द और निष्कर्ष",
    ), True),
    "bengali": SummaryLanguage("বাংলা (Bengali)", "Bengali", (
        "এক নজরে", "পটভূমি ও গবেষণার ফাঁক", "পদ্ধতি: কী এবং কীভাবে করা হয়েছে",
        "ফলাফল, সংখ্যাসহ", "ফলাফলের পেছনের বিজ্ঞান",
        "সীমাবদ্ধতা ও সমালোচনামূলক দৃষ্টি", "মূল শব্দ ও সারকথা",
    ), True),
    "marathi": SummaryLanguage("मराठी (Marathi)", "Marathi", (
        "एका दृष्टिक्षेपात", "पार्श्वभूमी आणि संशोधनातील उणीव", "पद्धत: काय आणि कसे केले",
        "निष्कर्ष, आकड्यांसह", "निष्कर्षांमागील विज्ञान",
        "मर्यादा आणि चिकित्सक दृष्टी", "महत्त्वाच्या संज्ञा आणि सारांश",
    ), True),
    "tamil": SummaryLanguage("தமிழ் (Tamil)", "Tamil", (
        "ஒரு பார்வையில்", "பின்னணி மற்றும் ஆய்வு இடைவெளி", "முறை: என்ன, எப்படி செய்யப்பட்டது",
        "முடிவுகள், எண்களுடன்", "முடிவுகளின் பின்னுள்ள அறிவியல்",
        "வரம்புகள் மற்றும் விமர்சனப் பார்வை", "முக்கிய சொற்கள் மற்றும் கருத்துகள்",
    ), True),
    "telugu": SummaryLanguage("తెలుగు (Telugu)", "Telugu", (
        "ఒక్క చూపులో", "నేపథ్యం మరియు పరిశోధన లోటు", "పద్ధతి: ఏమి, ఎలా చేశారు",
        "ఫలితాలు, సంఖ్యలతో", "ఫలితాల వెనుక ఉన్న శాస్త్రం",
        "పరిమితులు మరియు విమర్శనాత్మక దృష్టి", "ముఖ్య పదాలు మరియు సారాంశం",
    ), True),
    "urdu": SummaryLanguage("اردو (Urdu)", "Urdu", (
        "ایک نظر میں", "پس منظر اور تحقیقی خلا", "طریقہ: کیا اور کیسے کیا گیا",
        "نتائج، اعداد کے ساتھ", "نتائج کے پیچھے سائنس",
        "حدود اور تنقیدی نظر", "اہم اصطلاحات اور خلاصہ",
    ), True),
    "spanish": SummaryLanguage("Español (Spanish)", "Spanish", (
        "De un vistazo", "Contexto y vacío de investigación", "Método: qué se hizo y cómo",
        "Resultados, con cifras", "La ciencia detrás de los resultados",
        "Limitaciones y visión crítica", "Términos clave y conclusiones",
    )),
    "french": SummaryLanguage("Français (French)", "French", (
        "En bref", "Contexte et lacune de la recherche", "Méthode : ce qui a été fait et comment",
        "Résultats chiffrés", "La science derrière les résultats",
        "Limites et regard critique", "Termes clés et points à retenir",
    )),
    "german": SummaryLanguage("Deutsch (German)", "German", (
        "Auf einen Blick", "Hintergrund und Forschungslücke", "Methode: was wurde wie gemacht",
        "Ergebnisse in Zahlen", "Die Wissenschaft hinter den Ergebnissen",
        "Grenzen und kritischer Blick", "Schlüsselbegriffe und Kernaussagen",
    )),
    "portuguese": SummaryLanguage("Português (Portuguese)", "Portuguese", (
        "Em resumo", "Contexto e lacuna de pesquisa", "Método: o que foi feito e como",
        "Resultados, com números", "A ciência por trás dos resultados",
        "Limitações e visão crítica", "Termos-chave e conclusões",
    )),
    "italian": SummaryLanguage("Italiano (Italian)", "Italian", (
        "In sintesi", "Contesto e lacuna della ricerca", "Metodo: che cosa è stato fatto e come",
        "Risultati, con i numeri", "La scienza dietro i risultati",
        "Limiti e sguardo critico", "Termini chiave e conclusioni",
    )),
    "russian": SummaryLanguage("Русский (Russian)", "Russian", (
        "Кратко", "Контекст и пробел в исследованиях", "Метод: что и как было сделано",
        "Результаты в цифрах", "Наука за результатами",
        "Ограничения и критический взгляд", "Ключевые термины и выводы",
    ), True),
    "turkish": SummaryLanguage("Türkçe (Turkish)", "Turkish", (
        "Bir bakışta", "Arka plan ve araştırma boşluğu", "Yöntem: ne, nasıl yapıldı",
        "Sayılarla sonuçlar", "Sonuçların arkasındaki bilim",
        "Sınırlılıklar ve eleştirel bakış", "Anahtar terimler ve çıkarımlar",
    )),
    "indonesian": SummaryLanguage("Bahasa Indonesia (Indonesian)", "Indonesian", (
        "Sekilas", "Latar belakang dan celah penelitian", "Metode: apa yang dilakukan dan caranya",
        "Hasil, dengan angka", "Sains di balik hasil",
        "Keterbatasan dan tinjauan kritis", "Istilah kunci dan kesimpulan",
    )),
    "arabic": SummaryLanguage("العربية (Arabic)", "Modern Standard Arabic", (
        "نظرة سريعة", "الخلفية والفجوة البحثية", "المنهج: ماذا أُنجز وكيف",
        "النتائج بالأرقام", "العلم وراء النتائج",
        "القيود والنظرة النقدية", "المصطلحات الأساسية والخلاصات",
    ), True),
    "chinese": SummaryLanguage("简体中文 (Chinese)", "Simplified Chinese", (
        "概览", "研究背景与空白", "方法：做了什么、如何做", "结果与数据", "结果背后的科学",
        "局限与批判性思考", "关键术语与要点",
    ), True),
    "japanese": SummaryLanguage("日本語 (Japanese)", "Japanese", (
        "ひと目でわかる要点", "背景と研究上の課題", "方法：何をどのように行ったか", "結果と数値",
        "結果の科学的な意味", "限界と批判的視点", "重要用語とまとめ",
    ), True),
    "korean": SummaryLanguage("한국어 (Korean)", "Korean", (
        "한눈에 보기", "배경과 연구 공백", "방법: 무엇을 어떻게 했는가", "수치로 본 결과",
        "결과에 담긴 과학", "한계와 비판적 시각", "핵심 용어와 요점",
    ), True),
}
