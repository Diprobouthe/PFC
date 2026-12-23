"""Versioned draft questionnaires. Equal weights pending empirical validation."""
from dataclasses import dataclass
from types import MappingProxyType

from community.review_evaluation import assess


@dataclass(frozen=True)
class Question:
    key: str
    en: str
    el: str
    weight: float = 1.0


def q(key, en, el):
    return Question(key, en, el)


COMMON = (
    q("respect", "Were you treated respectfully?", "Σας αντιμετώπισαν με σεβασμό;"),
    q("terms", "Were the stated prices and terms respected?", "Τηρήθηκαν οι αναγραφόμενες τιμές και οι όροι;"),
)
QUESTIONNAIRES = MappingProxyType({
    "food": COMMON + (
        q("clean", "Was the space clean?", "Ήταν καθαρός ο χώρος;"),
        q("order", "Did you receive what you ordered?", "Παραλάβατε αυτό που παραγγείλατε;"),
        q("quality", "Was the food or drink satisfactory?", "Ήταν ικανοποιητικό το φαγητό ή το ποτό;"),
        q("time", "Was the waiting time acceptable?", "Ήταν αποδεκτός ο χρόνος αναμονής;"),
    ),
    "accommodation": COMMON + (
        q("clean", "Was your accommodation clean?", "Ήταν καθαρό το κατάλυμα;"),
        q("description", "Did the accommodation match its description?", "Ανταποκρινόταν το κατάλυμα στην περιγραφή του;"),
        q("facilities", "Did the advertised facilities work?", "Λειτουργούσαν οι αναφερόμενες παροχές;"),
    ),
    "transport": COMMON + (
        q("time", "Was the agreed timing respected?", "Τηρήθηκε ο συμφωνημένος χρόνος;"),
        q("condition", "Was the vehicle in satisfactory condition?", "Ήταν το όχημα σε ικανοποιητική κατάσταση;"),
        q("route", "Was the agreed journey provided?", "Πραγματοποιήθηκε η συμφωνημένη διαδρομή;"),
    ),
    "sports": COMMON + (
        q("condition", "Was the equipment or facility in satisfactory condition?", "Ήταν ο εξοπλισμός ή η εγκατάσταση σε ικανοποιητική κατάσταση;"),
        q("access", "Were the agreed facilities available?", "Ήταν διαθέσιμες οι συμφωνημένες παροχές;"),
        q("clean", "Was the space clean?", "Ήταν καθαρός ο χώρος;"),
    ),
    "shopping": COMMON + (
        q("description", "Did the product match its description?", "Ανταποκρινόταν το προϊόν στην περιγραφή του;"),
        q("condition", "Was the product in satisfactory condition?", "Ήταν το προϊόν σε ικανοποιητική κατάσταση;"),
        q("information", "Were your product questions answered clearly?", "Απαντήθηκαν με σαφήνεια οι ερωτήσεις σας για το προϊόν;"),
    ),
    "health": COMMON + (
        q("privacy", "Was your privacy respected?", "Έγινε σεβαστή η ιδιωτικότητά σας;"),
        q("clean", "Was the space clean?", "Ήταν καθαρός ο χώρος;"),
        q("information", "Were the service procedures explained clearly?", "Εξηγήθηκαν με σαφήνεια οι διαδικασίες της υπηρεσίας;"),
    ),
    "entertainment": COMMON + (
        q("description", "Did the event or experience match its description?", "Ανταποκρινόταν η εκδήλωση ή εμπειρία στην περιγραφή της;"),
        q("access", "Were the advertised facilities available?", "Ήταν διαθέσιμες οι αναφερόμενες παροχές;"),
        q("time", "Was the announced schedule respected?", "Τηρήθηκε το ανακοινωμένο πρόγραμμα;"),
    ),
    "services": COMMON + (
        q("delivery", "Was the agreed service provided?", "Παρασχέθηκε η συμφωνημένη υπηρεσία;"),
        q("time", "Was the agreed timing respected?", "Τηρήθηκε ο συμφωνημένος χρόνος;"),
        q("information", "Was the service explained clearly?", "Εξηγήθηκε με σαφήνεια η υπηρεσία;"),
    ),
})
VERSION = "1-draft"


def questionnaire(category_keys):
    keys = tuple(category_keys)
    if len(keys) != 1 or keys[0] not in QUESTIONNAIRES:
        raise ValueError("Exactly one supported business category is required")
    return QUESTIONNAIRES[keys[0]]


def evaluate(category_keys, answers, personal_score):
    questions = questionnaire(category_keys)
    return assess(answers, {item.key: item.weight for item in questions}, personal_score)
