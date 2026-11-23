"""
render.py - drawing and keyboard input (needs pygame). Read-only with respect to the game state.

    draw(screen, font, state, lines)   draw one frame; `lines` = extra HUD text lines
    read_keys(pressed, P1_KEYS)        pygame key state -> input bitmask for one player
"""
import pygame

from .simulation import (BLOCKSTUN, FIGHTER_W, GUARD, GUARDING, HITSTUN, JUMP, LEFT, MAX_HP,
                         PUNCH, RIGHT, STAGE_W, STATE_NAMES, THROW, hitbox, hurtbox, throwbox)

W, H = STAGE_W, 440
FLOOR_PX = 380
COLORS = [(80, 160, 255), (255, 110, 90)]

# (left, right, jump, punch, guard, throw)
P1_KEYS = (pygame.K_a, pygame.K_d, pygame.K_w, pygame.K_f, pygame.K_s, pygame.K_g)
P2_KEYS = (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_l, pygame.K_DOWN, pygame.K_k)
_BITS = (LEFT, RIGHT, JUMP, PUNCH, GUARD, THROW)


def read_keys(pressed, scheme):
    """pygame.key.get_pressed() + a key scheme -> input bitmask (one byte per player per frame)."""
    bits = 0
    for key, bit in zip(scheme, _BITS):
        if pressed[key]:
            bits |= bit
    return bits


def draw(screen, font, state, lines=()):
    screen.fill((24, 24, 32))
    pygame.draw.rect(screen, (55, 55, 66), (0, FLOOR_PX, W, H - FLOOR_PX))
    for i, f in enumerate(state.fighters):
        x1, x2, y1, y2 = hurtbox(f)
        body = pygame.Rect(x1, FLOOR_PX - y2, x2 - x1, y2 - y1)
        pygame.draw.rect(screen, (255, 255, 255) if f.state == HITSTUN else COLORS[i], body)
        pygame.draw.circle(screen, (20, 20, 20), (f.x + f.facing * 8, FLOOR_PX - f.y - 70), 4)
        if f.state in (GUARDING, BLOCKSTUN):           # shield on the side the fighter faces
            sx = f.x + f.facing * (FIGHTER_W // 2 + 2)
            pygame.draw.rect(screen, (160, 230, 255),
                             pygame.Rect(min(sx, sx + f.facing * 6), FLOOR_PX - y2, 6, y2 - y1))
        for box, color in ((hitbox(f), (255, 230, 80)), (throwbox(f), (90, 220, 120))):
            if box:                                    # yellow = punch hitbox, green = throw range
                pygame.draw.rect(screen, color, pygame.Rect(
                    box[0], FLOOR_PX - box[3], box[1] - box[0], box[3] - box[2]))
        label = font.render(STATE_NAMES[f.state], True, (170, 170, 180))
        screen.blit(label, (f.x - label.get_width() // 2, FLOOR_PX - y2 - 16))
        bar_w = max(0, f.hp) * 200 // MAX_HP
        bx = 20 if i == 0 else W - 20 - bar_w
        pygame.draw.rect(screen, COLORS[i], (bx, 12, bar_w, 14))
    if state.winner is not None:
        msg = "DRAW" if state.winner == -1 else "PLAYER %d WINS" % (state.winner + 1)
        img = font.render(msg, True, (255, 255, 255))
        screen.blit(img, ((W - img.get_width()) // 2, 140))
    for n, line in enumerate(lines):
        screen.blit(font.render(line, True, (200, 200, 210)), (12, 38 + n * 16))
    pygame.display.flip()
