# Distributed Duel

## Quick start

Developed and tested with Python 3.12.

Initialize environment:

```
python3 -m venv .venv
source .venv/bin/activate
pip install pygame
```

Two run on different machines (in the same local network):

```
machine R (e.g. 192.168.1.30):
    python3 -m netcode.referee_main
machines A and B:
    python3 -m netcode.player_main --referee 192.168.1.30:7002
```

For testing can be also be run on the same machine using different ports:

```
python3 -m netcode.referee_main --port 7002
python3 -m netcode.player_main --referee 127.0.0.1:7002   (in two terminals)
```

Spectators can join the game by connecting to the referee:

```
python3 -m netcode.spectator_main --referee 127.0.0.1:7002
```

## Project structure

`game/` - game logic\
`netcode/` - netcode and entrypoints\
`netcode/nodes/` - player, referee and spectator nodes\
`netcode/net/` - messages, UDP networking implementation and including configuration parameters


## Architecture

```mermaid
flowchart LR
    1["Player 1"] <-->|"UDP socket"| 2["Player 2"]
    1 <-->|"UDP socket"| R["Referee"]
    2 <-->|"UDP socket"| R
    R -.->|"UDP socket"| S["Spectators"]
```
