# Distributed Duel

## Project structure


## Usage

Python 3.12 is required.

## Architecture

```mermaid
flowchart LR
    1["Player 1"] <-->|"UDP socket"| 2["Player 2"]
    1 <-->|"UDP socket"| R["Referee"]
    2 <-->|"UDP socket"| R
    R -.->|"UDP socket"| S["Spectators"]
```

```mermaid
flowchart TB
    L["Lobby"]
    R1["Referee 1"]
    R2["Referee 2"]

    subgraph G1["Game 1"]
        P1a["Player 1"] <--> P2a["Player 2"]
        S1["Spectators"]
    end
    subgraph G2["Game 2"]
        P1b["Player 1"] <--> P2b["Player 2"]
        S2["Spectators"]
    end

    L <-.->|"game counts"| R1
    L <-.->|"game counts"| R2

    P1a <-.->|"join / assigned referee"| L
    P2a <-.-> L
    P1b <-.-> L
    P2b <-.-> L

    P1a <--> R1
    P2a <--> R1
    R1 -.->|"feed"| S1
    P1b <--> R2
    P2b <--> R2
    R2 -.->|"feed"| S2
```
