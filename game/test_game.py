"""
Rule tests for the combat triangle:  guard > punch,  throw > guard,  punch > throw.
Run from the project root:  python -m game.test_game     (or: pytest -q)
"""
from game import (GameState, FIGHTER_W, MAX_HP, CHIP_DAMAGE, THROW_DAMAGE, THROW_TOTAL,
                  PUNCH, GUARD, THROW, IDLE, ATTACK, HITSTUN, GUARDING, BLOCKSTUN, THROWING)


def duel(gap=10):
    """P0 on the left, P1 on the right, `gap` pixels between their edges."""
    st = GameState()
    st.fighters[0].x = 300
    st.fighters[1].x = 300 + FIGHTER_W + gap
    return st


def play(st, script, frames):
    """script: {frame: (p0_bits, p1_bits)}. Missing frames = no input."""
    for f in range(frames):
        st.step(script.get(f, (0, 0)))


def hold(bits0, bits1, frames):
    return {f: (bits0, bits1) for f in range(frames)}


def test_unblocked_punch_hurts():
    st = duel()
    play(st, {0: (PUNCH, 0)}, 8)
    assert st.fighters[1].hp < MAX_HP
    assert st.fighters[1].state == HITSTUN


def test_guard_blocks_punch():
    st = duel()
    script = hold(0, GUARD, 25)
    script[0] = (PUNCH, GUARD)
    play(st, script, 25)
    p1 = st.fighters[1]
    assert p1.hp == MAX_HP - CHIP_DAMAGE          # chip damage only
    assert p1.state == GUARDING                   # never entered hitstun, back to plain guard


def test_guard_in_blockstun_cannot_act_but_still_blocks():
    st = duel()
    script = {0: (PUNCH, GUARD)}
    for f in range(1, 7):
        script[f] = (0, GUARD)
    play(st, script, 6)                            # punch becomes active on frame 4
    assert st.fighters[1].state == BLOCKSTUN
    play(st, {}, 1)                                # guard released during blockstun...
    assert st.fighters[1].state == BLOCKSTUN       # ...but still locked in


def test_guard_only_works_facing_the_attacker():
    st = duel()
    p0, p1 = st.fighters
    p1.state, p1.timer, p1.facing = BLOCKSTUN, 5, 1   # blockstun does NOT re-face the opponent
    p0.state, p0.timer = ATTACK, 3                    # P0's punch turns active on the next step
    st.step((0, 0))
    assert p1.state == HITSTUN                        # facing the wrong way = not blocked


def test_throw_beats_guard():
    st = duel()
    script = hold(0, GUARD, 10)
    script[0] = (THROW, GUARD)
    play(st, script, 8)
    p1 = st.fighters[1]
    assert MAX_HP - THROW_DAMAGE - 2 <= p1.hp <= MAX_HP - THROW_DAMAGE
    assert p1.state == HITSTUN


def test_throw_out_of_range_whiffs_and_leaves_thrower_helpless():
    st = duel(gap=100)
    play(st, {0: (THROW, 0)}, 12)
    assert st.fighters[1].hp == MAX_HP
    assert st.fighters[0].state == THROWING        # still recovering
    play(st, {}, THROW_TOTAL)
    assert st.fighters[0].state == IDLE


def test_punch_beats_throw_startup():
    st = duel()
    # P1 punches on frame 0 (active frames 4-7); P0 starts a throw on frame 2 (active 5-6).
    play(st, {0: (0, PUNCH), 2: (THROW, 0)}, 9)
    assert st.fighters[0].hp < MAX_HP              # the throw-er got hit...
    assert st.fighters[1].hp == MAX_HP             # ...and the throw never happened


def test_simultaneous_throws_tech():
    st = duel()
    play(st, {0: (THROW, THROW)}, 5)
    assert [f.hp for f in st.fighters] == [MAX_HP, MAX_HP]
    assert all(f.state == HITSTUN for f in st.fighters)
    assert st.fighters[0].x < 300 and st.fighters[1].x > 300 + FIGHTER_W + 10   # pushed apart


def test_throw_needs_grounded_target():
    st = duel()
    st.fighters[1].y, st.fighters[1].vy = 30, 0    # P1 is airborne
    play(st, {0: (THROW, 0)}, 6)
    assert st.fighters[1].hp == MAX_HP


def test_player_order_does_not_matter():
    """Mirror the roles (who throws, who guards); the outcome must mirror too."""
    a = duel()
    script = hold(0, GUARD, 8)
    script[0] = (THROW, GUARD)
    play(a, script, 8)
    b = duel()
    script = hold(GUARD, 0, 8)
    script[0] = (GUARD, THROW)
    play(b, script, 8)
    assert a.fighters[1].hp == b.fighters[0].hp
    assert a.fighters[1].state == b.fighters[0].state == HITSTUN


# ---------------------------------------------------------------- determinism contract
def _script(n, seed):
    """Sticky random inputs, all six buttons."""
    import random
    rng, out, cur = random.Random(seed), [], 0
    for _ in range(n):
        if rng.random() < 0.15:
            cur = rng.randrange(64)
        out.append(cur)
    return out


def test_determinism():
    s1, s2 = _script(500, 7), _script(500, 8)
    sums = []
    for _ in range(2):
        st = GameState()
        for f in range(500):
            st.step((s1[f], s2[f]))
        sums.append(st.checksum())
    assert sums[0] == sums[1]


def test_snapshot_roundtrip():
    """Restoring a snapshot and replaying the same inputs must give the identical state."""
    s1, s2 = _script(200, 3), _script(200, 4)
    st = GameState()
    for f in range(100):
        st.step((s1[f], s2[f]))
    snap = st.snapshot()
    for f in range(100, 200):
        st.step((s1[f], s2[f]))
    first = st.checksum()
    st.restore(snap)
    for f in range(100, 200):
        st.step((s1[f], s2[f]))
    assert st.checksum() == first


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok  ", name)
