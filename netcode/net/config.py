INPUT_DELAY = 3
REDUNDANCY = 8
CHECKSUM_INTERVAL = 30
HISTORY = 4 * CHECKSUM_INTERVAL
MAX_REPORTS = 4
HEARTBEAT_TIMEOUT = 60
RECONNECT_WINDOW = 60 * 15
RESEND_AFTER = 20

# TODO: CHECK
# Verdict bit masks
REFEREE_BIT = 1 << 2
ALL_WRONG = 0b111

# Reserved Heartbeat.sender value for referee to player heartbeats
REFEREE_SENDER = 255

# Stop.reason
STOP_TIMEOUT = 1
STOP_PAUSE = 2  # the opponent disconnected: freeze, the referee will send Start to resume
STOP_OPPONENT_LEFT = 3  # the opponent did not rejoin in time: the match is over, you win

PLAYERS = (0, 1)

SPECTATOR_SENDER = 254
MAX_SPECTATORS = 8
SPECTATOR_HISTORY = 10 * CHECKSUM_INTERVAL
SPECTATOR_BATCH = 32