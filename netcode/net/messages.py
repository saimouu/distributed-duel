
from dataclasses import dataclass
 
 
@dataclass(frozen=True)
class Input:
    """Player -> opponent
 
    `bits[i]` is the input of player `sender` for frame `start + i`.
    """
    sender: int
    start: int
    bits: tuple
