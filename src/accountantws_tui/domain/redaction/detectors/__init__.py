from .address import AddressDetector
from .base import DetectionContext, Detector, KnownPerson
from .financial import BankDetector
from .identifiers import EinDetector, SsnDetector
from .names import NameDetector
from .personal import DobDetector, EmailDetector, GovernmentIdDetector, HealthIdDetector, PhoneDetector, PinDetector
from ..categories import Category

__all__ = ["Detector", "DetectionContext", "KnownPerson", "build_detectors"]


def build_detectors(categories: frozenset[Category], context: DetectionContext) -> list[Detector]:
    """One detector per enabled text category (BARCODE is handled on images, not in text)."""
    factories = {
        Category.NAME: lambda: NameDetector(context.known_people), Category.SSN: SsnDetector, Category.ADDRESS: AddressDetector,
        Category.BANK: BankDetector, Category.DOB: DobDetector, Category.PHONE: PhoneDetector, Category.EMAIL: EmailDetector,
        Category.GOVERNMENT_ID: GovernmentIdDetector, Category.PIN: PinDetector, Category.HEALTH_ID: HealthIdDetector, Category.EIN: EinDetector,
    }
    return [factory() for category, factory in factories.items() if category in categories]
