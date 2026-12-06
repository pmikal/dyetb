from dataclasses import dataclass


@dataclass
class Invoice:
    number: str
    amount: int
    currency: str
