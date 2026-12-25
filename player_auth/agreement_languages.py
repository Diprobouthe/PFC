"""Agreement-specific locale selection; does not change the app's global locale."""
from django.conf import settings
from .models import AgreementVersion

LANGUAGES = {"el": "Ελληνικά", "en": "English", "fr": "Français", "th": "ไทย"}
LABEL_KEYS = (
    "language", "user_title", "partner_title", "apply_title", "accept_user",
    "accept_partner", "authorized", "representative", "email", "business",
    "continue", "cancel", "submit", "accept", "already", "previous",
    "application_notice", "back_directory", "back_business", "accepted",
    "changed", "login_notice", "relogin", "login", "return_notice",
)
LABELS = {
    "el": (
        "Γλώσσα", "Όροι Χρήσης PFC", "Όροι συνεργασίας", "Γίνε συνεργάτης",
        "Διάβασα και αποδέχομαι τους Όρους Χρήσης.",
        "Διάβασα και αποδέχομαι τους Όρους Συνεργασίας.",
        "Δηλώνω ότι έχω εξουσιοδότηση να ενεργώ για την επιχείρηση.",
        "Ονοματεπώνυμο εκπροσώπου", "Email επικοινωνίας", "Επωνυμία επιχείρησης",
        "Συνέχεια", "Ακύρωση", "Υποβολή αίτησης", "Αποδοχή",
        "Έχεις αποδεχθεί την τρέχουσα έκδοση.",
        "Η προηγούμενη αποδεκτή συμφωνία παραμένει σε ισχύ μέχρι τη νέα αποδοχή ή τη νόμιμη λύση της συνεργασίας.",
        "Η αίτηση δεν ενεργοποιεί αυτόματα συνεργασία. Θα εξεταστεί από την πετΑ.",
        "Επιστροφή στον κατάλογο", "Επιστροφή στην επιχείρηση", "Αποδοχή",
        "Οι όροι ή η γλώσσα άλλαξαν. Ελέγξτε το κείμενο και αποδεχθείτε το εκ νέου.",
        "Για να καταγράψουμε την αποδοχή στο όνομά σου, συνδέσου με Google ή με τον κωδικό email σου.",
        "Αποσύνδεση και νέα σύνδεση", "Σύνδεση", "Μετά τη σύνδεση, επίστρεψε στην αίτηση από τον κατάλογο επιχειρήσεων.",
    ),
    "en": (
        "Language", "PFC Terms of Use", "Partnership terms", "Become a partner",
        "I have read and accept the Terms of Use.", "I have read and accept the Partnership Terms.",
        "I declare that I am authorized to act on behalf of the business.",
        "Representative's full name", "Contact email", "Business name",
        "Continue", "Cancel", "Submit application", "Accept",
        "You have accepted the current version.",
        "The previous accepted agreement remains in force until new acceptance or lawful termination of the partnership.",
        "Applying does not activate a partnership automatically. πετΑ will review the application.",
        "Back to directory", "Back to business", "Acceptance",
        "The terms or language have changed. Review the text and accept it again.",
        "To record acceptance in your name, sign in with Google or your email code.",
        "Sign out and sign in again", "Sign in", "After signing in, return to the application from the business directory.",
    ),
    "fr": (
        "Langue", "Conditions d'utilisation de PFC", "Conditions de partenariat", "Devenir partenaire",
        "J'ai lu et j'accepte les Conditions d'utilisation.", "J'ai lu et j'accepte les Conditions de partenariat.",
        "Je déclare être autorisé à agir au nom de l'entreprise.",
        "Nom complet du représentant", "Courriel de contact", "Raison sociale",
        "Continuer", "Annuler", "Envoyer la demande", "Accepter",
        "Vous avez accepté la version actuelle.",
        "L'accord précédemment accepté reste en vigueur jusqu'à la nouvelle acceptation ou la cessation légale du partenariat.",
        "La demande n'active pas automatiquement le partenariat. πετΑ l'examinera.",
        "Retour à l'annuaire", "Retour à l'entreprise", "Acceptation",
        "Les conditions ou la langue ont changé. Consultez le texte et acceptez-le à nouveau.",
        "Pour enregistrer l'acceptation à votre nom, connectez-vous avec Google ou votre code de courriel.",
        "Se déconnecter et se reconnecter", "Se connecter", "Après connexion, revenez à la demande depuis l'annuaire des entreprises.",
    ),
    "th": (
        "ภาษา", "ข้อกำหนดการใช้งาน PFC", "ข้อกำหนดความร่วมมือ", "สมัครเป็นพันธมิตร",
        "ฉันได้อ่านและยอมรับข้อกำหนดการใช้งาน", "ฉันได้อ่านและยอมรับข้อกำหนดความร่วมมือ",
        "ข้าพเจ้าขอรับรองว่าได้รับอนุญาตให้ดำเนินการแทนธุรกิจ",
        "ชื่อและนามสกุลผู้แทน", "อีเมลติดต่อ", "ชื่อธุรกิจ",
        "ดำเนินการต่อ", "ยกเลิก", "ส่งคำขอ", "ยอมรับ",
        "คุณได้ยอมรับฉบับปัจจุบันแล้ว",
        "ข้อตกลงที่ยอมรับก่อนหน้ายังคงมีผลจนกว่าจะมีการยอมรับใหม่หรือยุติความร่วมมือโดยชอบด้วยกฎหมาย",
        "การยื่นคำขอไม่ทำให้ความร่วมมือเริ่มมีผลโดยอัตโนมัติ πετΑ จะตรวจสอบคำขอ",
        "กลับไปยังรายชื่อธุรกิจ", "กลับไปยังธุรกิจ", "การยอมรับ",
        "ข้อกำหนดหรือภาษาเปลี่ยนแปลงแล้ว โปรดตรวจสอบข้อความและยอมรับอีกครั้ง",
        "เพื่อบันทึกการยอมรับในชื่อของคุณ โปรดเข้าสู่ระบบด้วย Google หรือรหัสอีเมล",
        "ออกจากระบบและเข้าสู่ระบบใหม่", "เข้าสู่ระบบ", "หลังเข้าสู่ระบบ กลับมาที่คำขอจากรายชื่อธุรกิจ",
    ),
}


def active_agreement(kind, request=None):
    setting = {"user": "PFC_USER_TERMS_VERSION", "partner": "PFC_PARTNER_TERMS_VERSION"}[kind]
    version = getattr(settings, setting, "")
    if not version:
        return None
    language = "el"
    if request is not None:
        language = request.GET.get("lang", getattr(request, "LANGUAGE_CODE", "el")).lower().split("-")[0]
    rows = AgreementVersion.objects.filter(kind=kind, version=version)
    if language in LANGUAGES and language != "el":
        translated = rows.filter(language=language).first()
        if translated:
            return translated
    return rows.get(language="el")


def same_version(agreement):
    """Match the version, not the translation, while preserving the original FK."""
    return dict(agreement__kind=agreement.kind, agreement__version=agreement.version)


def agreement_context(agreement):
    language = agreement.language if agreement else "el"
    choices = []
    if agreement:
        available = set(AgreementVersion.objects.filter(kind=agreement.kind, version=agreement.version)
                        .values_list("language", flat=True))
        choices = [(code, label) for code, label in LANGUAGES.items() if code in available]
    return {"agreement": agreement, "agreement_languages": choices,
            "agreement_ui": dict(zip(LABEL_KEYS, LABELS[language]))}
