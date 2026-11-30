"""
Local run: two player nodes and a referee node in one process, each with its own GameState.
All nodes communicate only via LocalNetwork. They have no shared state.

    python -m netcode.local_main        (run from the project root)

  Left panel  = node p0, controls: A / D move, W jump, F punch, S guard (hold), G throw
  Right panel = node p1, controls: arrows move/jump, L punch, Down guard (hold), K throw
  Esc quits.

  Fault injection, to watch the checksum vote and the repair happen:
    F1 = corrupt p0's state   F2 = corrupt p1's state   F3 = corrupt the referee's state
    F4 = corrupt both players (nobody agrees -> rollback to the last good checkpoint)
  The fault shows up as DESYNC! until the next checkpoint (every CHECKSUM_INTERVAL frames),
  then the referee's verdict appears in the HUD and the state is repaired.

Each panel shows the node's own frame number and the checksum of its own game state,
plus the referee's frame and latest verdict.
"""
import pygame

from game.render import H, P1_KEYS, P2_KEYS, W, draw, read_keys
from game.simulation import GameState

from .net.config import ALL_WRONG, REFEREE_BIT
from .net.transport import LocalNetwork
from .nodes.player import PlayerNode
from .nodes.referee import RefereeNode

GAP = 10


def sync_status(p0, p1):
    """Compare the two nodes' states (only meaningful when both are at the same frame)."""
    if p0.state.frame != p1.state.frame:
        return "frames differ (%d / %d)" % (p0.state.frame, p1.state.frame)
    if p0.state.checksum() == p1.state.checksum():
        return "SYNC OK"
    return "DESYNC!"


def mask_text(mask):
    if mask == ALL_WRONG:
        return "all differ -> rollback"
    wrong = [n for n, bit in (("p0", 1), ("p1", 2), ("referee", REFEREE_BIT)) if mask & bit]
    return "wrong: " + ", ".join(wrong)


def referee_lines(ref):
    """Short HUD summary of the referee: its progress and the last non-trivial verdict."""
    lines = ["ref frame %d | last good %d" % (ref.state.frame, ref.last_good[0])]
    if ref.paused:
        lines.append("referee: player silent, paused")
    bad = [e for e in ref.events if e[1] == "verdict" and e[3]]
    if bad:
        _, _, frame, mask = bad[-1]
        lines.append("last verdict @%d: %s" % (frame, mask_text(mask)))
    return lines


def hud(name, node, status, ref):
    return [
        "%s | frame %d" % (name, node.state.frame),
        "checksum %08x" % node.state.checksum(),
        status,
    ] + referee_lines(ref)


def corrupt(state, fighter):
    """Make a state silently wrong, like a bug or a bit flip would."""
    state.fighters[fighter].hp -= 1


def main():
    pygame.init()
    screen = pygame.display.set_mode((2 * W + GAP, H))
    pygame.display.set_caption("netcode - local, 2 players + referee")
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()

    net = LocalNetwork()
    addrs = {0: "p0", 1: "p1"}
    p0 = PlayerNode(0, net.register("p0"), "p1", "ref", GameState())
    p1 = PlayerNode(1, net.register("p1"), "p0", "ref", GameState())
    ref = RefereeNode(net.register("ref"), addrs, GameState())

    panels = (pygame.Surface((W, H)), pygame.Surface((W, H)))

    running = True
    while running:
        for e in pygame.event.get():
            if e.type == pygame.QUIT or (
                e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE
            ):
                running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_F1:
                    corrupt(p0.state, 0)
                elif e.key == pygame.K_F2:
                    corrupt(p1.state, 0)
                elif e.key == pygame.K_F3:
                    corrupt(ref.state, 0)
                elif e.key == pygame.K_F4:
                    corrupt(p0.state, 0)
                    corrupt(p1.state, 1)

        pressed = pygame.key.get_pressed()
        p0.tick(read_keys(pressed, P1_KEYS))
        p1.tick(read_keys(pressed, P2_KEYS))
        ref.tick()
        net.tick()

        status = sync_status(p0, p1)
        draw(panels[0], font, p0.state, hud("p0", p0, status, ref))
        draw(panels[1], font, p1.state, hud("p1", p1, status, ref))

        screen.fill((0, 0, 0))
        screen.blit(panels[0], (0, 0))
        screen.blit(panels[1], (W + GAP, 0))
        pygame.display.flip()
        clock.tick(60)
    pygame.quit()


if __name__ == "__main__":
    main()