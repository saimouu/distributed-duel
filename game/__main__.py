"""
Local hot-seat game, no netcode:   python -m game        (run from the project root)

  P1: A / D move, W jump, F punch, S guard (hold), G throw
  P2: arrows move/jump, L punch, Down guard (hold), K throw
  Esc quits.
"""

import pygame

from .render import H, P1_KEYS, P2_KEYS, W, draw, read_keys
from .simulation import GameState


def main():
    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("fighting game - local")
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()
    state = GameState()

    running = True
    while running:
        for e in pygame.event.get():
            if e.type == pygame.QUIT or (
                e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE
            ):
                running = False
        pressed = pygame.key.get_pressed()
        state.step(
            (read_keys(pressed, P1_KEYS), read_keys(pressed, P2_KEYS))
        )  # one frame per tick
        draw(screen, font, state, ["local | frame %d" % state.frame])
        clock.tick(60)
    pygame.quit()


if __name__ == "__main__":
    main()
