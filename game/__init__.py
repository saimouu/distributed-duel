"""
The game, without any netcode.

    from game import GameState, LEFT, RIGHT, JUMP, PUNCH, GUARD, THROW

This package never imports pygame, so it can be used from headless nodes and tests.
Drawing and keyboard reading live in game.render (needs pygame).
"""
from .simulation import *  # noqa: F401,F403
