"""Cronus identifier indices used by the device layer.

The slot numbers come from docs/IDENTIFIERS.json (`equivalence_by_index`).
tests/devices/test_indices.py checks every constant here against that file,
so a regenerated IDENTIFIERS.json can't silently drift from this table.
"""

# Index -> {family: names} lives in IDENTIFIERS.json; these are the slots the
# physical pads and output backends read or write.
GUIDE = 0          # XB360_XBOX / PS4_PS / PS5_PS
BACK = 1           # XB360_BACK / PS4_SHARE / PS5_SHARE
START = 2          # XB360_START / PS4_OPTIONS / PS5_OPTIONS
RB = 3             # XB360_RB / PS4_R1
RT = 4             # XB360_RT / PS4_R2
RS = 5             # XB360_RS / PS4_R3
LB = 6             # XB360_LB / PS4_L1
LT = 7             # XB360_LT / PS4_L2
LS = 8             # XB360_LS / PS4_L3
RX = 9
RY = 10
LX = 11
LY = 12
UP = 13
DOWN = 14
LEFT = 15
RIGHT = 16
Y = 17             # XB360_Y / PS4_TRIANGLE
B = 18             # XB360_B / PS4_CIRCLE
A = 19             # XB360_A / PS4_CROSS
X = 20             # XB360_X / PS4_SQUARE
SHARE_XB1 = 21     # XB1_SHARE (PS4/PS5 use 21 for ACCX)
ACCX = 21
ACCY = 22
ACCZ = 23
GYROX = 24
GYROY = 25
GYROZ = 26
TOUCH = 27         # PS4_TOUCH / PS5_TOUCH (touchpad click)
FINGER1X = 28
FINGER1Y = 29
FINGER1 = 30
FINGER2X = 31
FINGER2Y = 32
FINGER2 = 33
PR1 = 34           # XB1_PR1 (Elite upper right paddle)
PR2 = 35
PL1 = 36
PL2 = 37
MUTE = 50          # PS5_MUTE

# The input/output state arrays cover every index up to MUTE.
SLOTS = MUTE + 1

# Value kinds, used by normalization and by the neutral frame.
STICKS = (RX, RY, LX, LY)
TRIGGERS = (RT, LT)
MOTION = (ACCX, ACCY, ACCZ, GYROX, GYROY, GYROZ)
TOUCH_AXES = (FINGER1X, FINGER1Y, FINGER2X, FINGER2Y)
