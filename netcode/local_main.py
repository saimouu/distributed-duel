"""
Local run: currently runs both player nodes in one process, each having its own GameState and panel.
All nodes communicate only via LocalNetwork. They have no shared state.

    python -m netcode.local_main        (run from the project root)

  Left panel  = node p0, controls: A / D move, W jump, F punch, S guard (hold), G throw
  Right panel = node p1, controls: arrows move/jump, L punch, Down guard (hold), K throw
  Esc quits.

Each panel shows the node's own frame number and the checksum of its own game state.
"""
import pygame

from game.render import H, P1_KEYS, P2_KEYS, W, draw, read_keys
from game.simulation import GameState

from .net.transport import LocalNetwork
from .nodes.player import PlayerNode

GAP = 10


def sync_status(p0, p1):
    """Compare the two nodes' states (only meaningful when both are at the same frame)."""
    if p0.state.frame != p1.state.frame:
        return "frames differ (%d / %d)" % (p0.state.frame, p1.state.frame)
    if p0.state.checksum() == p1.state.checksum():
        return "SYNC OK"
    return "DESYNC!"


def hud(name, node, status):
    return [
        "%s | frame %d" % (name, node.state.frame),
        "checksum %08x" % node.state.checksum(),
        status,
    ]


def main():
    pygame.init()
    screen = pygame.display.set_mode((2 * W + GAP, H))
    pygame.display.set_caption("netcode - local, 2 nodes")
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()

    net = LocalNetwork()
    p0 = PlayerNode(0, net.register("p0"), "p1", GameState())
    p1 = PlayerNode(1, net.register("p1"), "p0", GameState())

    panels = (pygame.Surface((W, H)), pygame.Surface((W, H)))

    running = True
    while running:
        for e in pygame.event.get():
            if e.type == pygame.QUIT or (
                e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE
            ):
                running = False

        pressed = pygame.key.get_pressed()
        p0.tick(read_keys(pressed, P1_KEYS))
        p1.tick(read_keys(pressed, P2_KEYS))
        net.tick()

        status = sync_status(p0, p1)
        draw(panels[0], font, p0.state, hud("p0", p0, status))
        draw(panels[1], font, p1.state, hud("p1", p1, status))

        screen.fill((0, 0, 0))
        screen.blit(panels[0], (0, 0))
        screen.blit(panels[1], (W + GAP, 0))
        pygame.display.flip()
        clock.tick(60)
    pygame.quit()


if __name__ == "__main__":
    main()