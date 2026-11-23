"""
simulation.py - the deterministic fighting-game simulation (no networking in here).

RULES FOR THIS FILE (they are what make rollback possible):
  * integers only: no float math, no time.time(), no `random` module, no I/O
  * ALL game state lives in GameState and is captured by snapshot()
  * step() depends only on (state, inputs) -- nothing else
  * never iterate over sets or other unordered things in here

Rendering, audio, particles, screen shake etc. must live OUTSIDE this file
and only *read* the state. They are never rolled back.

COMBAT TRIANGLE
  guard beats punch   (blocked punch = chip damage + blockstun)
  throw beats guard   (and beats a punch that is still in startup/recovery)
  punch beats throw   (a punch that lands during a throw's startup or whiff cancels it)
  both throw on the same frame -> "tech": nobody takes damage, both are pushed apart
"""
import zlib
from dataclasses import dataclass

# ---- input bits: one byte per player per frame (6 bits used) ----
LEFT, RIGHT, JUMP, PUNCH, GUARD, THROW = 1, 2, 4, 8, 16, 32

# ---- fighter states ----
IDLE, ATTACK, HITSTUN, GUARDING, BLOCKSTUN, THROWING = 0, 1, 2, 3, 4, 5
STATE_NAMES = ("IDLE", "PUNCH", "HITSTUN", "GUARD", "BLOCKSTUN", "THROW")

# ---- tuning. Units: pixels and frames (60 frames = 1 second). All ints. ----
STAGE_W = 640
FIGHTER_W = 40
FIGHTER_H = 90
WALK_SPEED = 4
JUMP_VEL = 16
GRAVITY = 1
MAX_HP = 100

PUNCH_STARTUP = 4        # frames before the hitbox appears
PUNCH_ACTIVE = 4         # frames the hitbox is live
PUNCH_TOTAL = 18         # frames until the fighter is free again
PUNCH_REACH = 45         # hitbox length, measured from the fighter's edge
HITSTUN_FRAMES = 14
KNOCKBACK = 8

CHIP_DAMAGE = 1          # damage taken through a block
BLOCKSTUN_FRAMES = 10    # defender is locked in guard this long after blocking
BLOCK_PUSH = 4           # pushback speed when blocking

THROW_STARTUP = 3        # faster than a punch...
THROW_ACTIVE = 2
THROW_TOTAL = 30         # ...but a whiffed throw leaves you helpless for a long time
THROW_HIT_RECOVERY = 10  # after a connected throw the thrower is free this many frames before the end
THROW_REACH = 30         # much shorter range than a punch
THROW_DAMAGE = 14
THROWN_STUN = 24
TECH_STUN = 10

REMATCH_DELAY = 180      # frames after a KO before the round resets


@dataclass
class Fighter:
    x: int
    facing: int = 1          # +1 = facing right, -1 = facing left
    y: int = 0               # height above the floor (y grows upward)
    vx: int = 0
    vy: int = 0
    hp: int = MAX_HP
    state: int = IDLE
    timer: int = 0           # frames spent in ATTACK/THROWING; frames LEFT in HITSTUN/BLOCKSTUN
    hit_landed: int = 0      # 1 once the current punch/throw has connected

    def pack(self):
        # Field order MUST match the dataclass order (Fighter(*packed) is used in restore()).
        return (self.x, self.facing, self.y, self.vx, self.vy,
                self.hp, self.state, self.timer, self.hit_landed)


def _new_fighters():
    return [Fighter(x=200, facing=1), Fighter(x=440, facing=-1)]


# ---- geometry helpers (also used by the renderer) ----
def hurtbox(f):
    """(x1, x2, y1, y2) of the body."""
    return (f.x - FIGHTER_W // 2, f.x + FIGHTER_W // 2, f.y, f.y + FIGHTER_H)


def hitbox(f):
    """(x1, x2, y1, y2) of the punch while it is in its active frames, else None."""
    if f.state != ATTACK:
        return None
    if not (PUNCH_STARTUP <= f.timer < PUNCH_STARTUP + PUNCH_ACTIVE):
        return None
    near = f.x + f.facing * (FIGHTER_W // 2)
    far = near + f.facing * PUNCH_REACH
    return (min(near, far), max(near, far), f.y + 40, f.y + 70)


def throwbox(f):
    """(x1, x2, y1, y2) of the grab while it is in its active frames, else None."""
    if f.state != THROWING:
        return None
    if not (THROW_STARTUP <= f.timer < THROW_STARTUP + THROW_ACTIVE):
        return None
    near = f.x + f.facing * (FIGHTER_W // 2)
    far = near + f.facing * THROW_REACH
    return (min(near, far), max(near, far), f.y, f.y + 60)


def _overlap(a, b):
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]


def _punch_connects(atk, vic):
    hb = hitbox(atk)
    return hb is not None and not atk.hit_landed and _overlap(hb, hurtbox(vic))


def _throw_connects(atk, vic):
    tb = throwbox(atk)
    # Throws only work on grounded opponents who are not already in hitstun.
    return (tb is not None and not atk.hit_landed
            and vic.y == 0 and vic.state != HITSTUN
            and _overlap(tb, hurtbox(vic)))


def _blocks(vic, atk):
    """Is `vic` guarding AND facing the attacker?"""
    if vic.state not in (GUARDING, BLOCKSTUN):
        return False
    toward_attacker = 1 if atk.x > vic.x else -1
    return vic.facing == toward_attacker


def checksum_snapshot(snap):
    """Checksum of a snapshot tuple. repr() of nested int tuples is deterministic."""
    return zlib.crc32(repr(snap).encode()) & 0xFFFFFFFF


class GameState:
    def __init__(self):
        self.frame = 0
        self.rng = 12345          # PRNG state is part of the game state!
        self.over_timer = 0
        self.fighters = _new_fighters()

    # ---- save / load: this is what rollback leans on ----
    def snapshot(self):
        return (self.frame, self.rng, self.over_timer,
                tuple(f.pack() for f in self.fighters))

    def restore(self, snap):
        self.frame, self.rng, self.over_timer, packed = snap
        self.fighters = [Fighter(*p) for p in packed]

    def checksum(self):
        return checksum_snapshot(self.snapshot())

    # ---- deterministic PRNG (LCG) ----
    def rand(self):
        self.rng = (self.rng * 1103515245 + 12345) & 0x7FFFFFFF
        return self.rng >> 16

    @property
    def winner(self):
        """None while fighting, 0 or 1 for the winner, -1 for a double KO."""
        d0, d1 = (f.hp <= 0 for f in self.fighters)
        if d0 and d1:
            return -1
        if d0:
            return 1
        if d1:
            return 0
        return None

    # ---- the simulation step ----
    def step(self, inputs):
        """Advance exactly one frame. inputs = (p0_bits, p1_bits)."""
        over = self.winner is not None
        if over:
            inputs = (0, 0)
            self.over_timer += 1

        for i in (0, 1):
            self._control(i, inputs[i])
        for f in self.fighters:
            self._physics(f)
        if not over:
            self._resolve_hits()
        if over and self.over_timer >= REMATCH_DELAY:
            self.fighters = _new_fighters()
            self.over_timer = 0
        self.frame += 1

    @staticmethod
    def _face(me, opp):
        if opp.x != me.x:
            me.facing = 1 if opp.x > me.x else -1

    def _control(self, i, inp):
        me = self.fighters[i]
        opp = self.fighters[1 - i]
        grounded = me.y == 0

        # --- 1. advance whatever the fighter is currently doing ---
        if me.state in (HITSTUN, BLOCKSTUN):
            me.timer -= 1
            if me.timer <= 0:
                me.state, me.timer = IDLE, 0
        elif me.state == ATTACK:
            me.timer += 1
            if grounded:
                me.vx = 0
            if me.timer >= PUNCH_TOTAL:
                me.state, me.timer = IDLE, 0
        elif me.state == THROWING:
            me.timer += 1
            if grounded:
                me.vx = 0
            if me.timer >= THROW_TOTAL:
                me.state, me.timer = IDLE, 0
        elif me.state == GUARDING:
            if grounded and inp & GUARD:
                me.vx = 0                       # holding guard: stay put, keep facing the opponent
                self._face(me, opp)
            else:
                me.state, me.timer = IDLE, 0    # released: act on this frame's input below

        # --- 2. a free fighter picks a new action ---
        # Priority: throw > guard > punch > walk/jump
        if me.state == IDLE:
            if grounded:
                self._face(me, opp)
                me.vx = (WALK_SPEED if inp & RIGHT else 0) - (WALK_SPEED if inp & LEFT else 0)
                if inp & JUMP:
                    me.vy = JUMP_VEL
            if grounded and inp & THROW:
                me.state, me.timer, me.hit_landed = THROWING, 0, 0
                me.vx, me.vy = 0, 0              # a throw cancels a same-frame jump
            elif grounded and inp & GUARD:
                me.state, me.timer = GUARDING, 0
                me.vx, me.vy = 0, 0
            elif inp & PUNCH:
                me.state, me.timer, me.hit_landed = ATTACK, 0, 0
                if grounded:
                    me.vx = 0

    def _physics(self, f):
        f.x += f.vx
        if f.y > 0 or f.vy > 0:
            f.y += f.vy
            f.vy -= GRAVITY
            if f.y <= 0:
                f.y, f.vy = 0, 0
        if f.y == 0 and f.state in (HITSTUN, BLOCKSTUN) and f.vx != 0:
            f.vx += -1 if f.vx > 0 else 1          # friction while sliding back
        half = FIGHTER_W // 2
        f.x = max(half, min(STAGE_W - half, f.x))

    def _resolve_hits(self):
        f = self.fighters

        # ---- 1. throws. Decide for BOTH fighters first, then apply, so player order
        #         never matters. Throws are resolved before punches: a fighter who gets
        #         grabbed is in HITSTUN afterwards, which cancels their own punch.
        throws = [i for i in (0, 1) if _throw_connects(f[i], f[1 - i])]
        if len(throws) == 2:
            for fi in f:                            # simultaneous grabs -> tech
                fi.hit_landed = 1
                fi.state, fi.timer = HITSTUN, TECH_STUN
                fi.vx = -fi.facing * KNOCKBACK
        else:
            for i in throws:
                atk, vic = f[i], f[1 - i]
                atk.hit_landed = 1
                atk.timer = max(atk.timer, THROW_TOTAL - THROW_HIT_RECOVERY)
                vic.hp = max(0, vic.hp - (THROW_DAMAGE + self.rand() % 3))
                vic.state, vic.timer = HITSTUN, THROWN_STUN
                vic.vx, vic.vy = atk.facing * 6, 8   # flung away and up

        # ---- 2. punches (also decided for both fighters before applying) ----
        hits = [i for i in (0, 1) if _punch_connects(f[i], f[1 - i])]
        for i in hits:
            atk, vic = f[i], f[1 - i]
            atk.hit_landed = 1
            if _blocks(vic, atk):
                vic.hp = max(0, vic.hp - CHIP_DAMAGE)
                vic.state, vic.timer = BLOCKSTUN, BLOCKSTUN_FRAMES
                vic.vx = atk.facing * BLOCK_PUSH
            else:
                vic.hp = max(0, vic.hp - (8 + self.rand() % 3))
                vic.state, vic.timer = HITSTUN, HITSTUN_FRAMES
                vic.vx = atk.facing * KNOCKBACK
