# Fighting game (no netcode)

```
fighting_game/
  game/        the game itself: deterministic simulation, drawing, local 2-player mode, tests
  netcode/     empty: your rollback netcode goes here
```

Run everything from this folder (the project root).

| What | Command |
|---|---|
| Play locally, 2 players on one keyboard (needs `pip install pygame`) | `python -m game` |
| Run the rule tests (no pygame needed) | `python -m game.test_game` |

Local controls: P1 `A`/`D` move, `W` jump, `F` punch, `S` guard (hold), `G` throw. P2 arrows move/jump, `L` punch, `Down` guard (hold), `K` throw. `Esc` quits.

## What the game gives the netcode

```python
from game import GameState, LEFT, RIGHT, JUMP, PUNCH, GUARD, THROW
from game.render import draw, read_keys, P1_KEYS, P2_KEYS     # optional, needs pygame
```

| Thing | Meaning |
|---|---|
| `GameState()` | a new match |
| `state.step((p0_bits, p1_bits))` | advance exactly one frame (60 per second) |
| input bits | one byte per player per frame: `LEFT=1 RIGHT=2 JUMP=4 PUNCH=8 GUARD=16 THROW=32` |
| `state.snapshot()` / `state.restore(snap)` | save / load the complete state (a tuple of ints) |
| `state.checksum()` (`checksum_snapshot(snap)`) | CRC32 of a snapshot, for comparing states |
| `state.frame`, `state.winner` | frame counter; `None` while fighting, `0`/`1` winner, `-1` double KO |
| `draw(screen, font, state, lines)` | draw one frame plus HUD text lines (reads the state only) |
| `read_keys(pygame.key.get_pressed(), P1_KEYS)` | keyboard to input bits |

`game` never imports pygame (only `game.render` does), so headless nodes can use it directly.

## One thing to decide: snapshot/restore/checksum

I left `snapshot()`, `restore()` and `checksum()` in the game because only the state class knows its own fields, and a missing field makes rollback desync in confusing ways. If you would rather write them yourselves, delete them from `game/simulation.py`. The state is: `frame`, `rng`, `over_timer`, and per fighter `x, facing, y, vx, vy, hp, state, timer, hit_landed`. `test_snapshot_roundtrip` checks that you covered everything.

## Rules the simulation follows (keep them if you change it)

* integers only: no floats, no `random`, no clock, no I/O
* all state lives in `GameState`
* `step()` depends only on (state, inputs)
* never iterate over sets or other unordered collections
* drawing, sound and effects stay outside `game/simulation.py` and never change the state
