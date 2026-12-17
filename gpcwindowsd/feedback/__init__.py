"""Feedback path, game/VM -> physical pad (directions.md 4.4).

rumble: EV_FF forwarding with get/set/block/reset_rumble.
pspad: DS4/DualSense lightbar and DualSense adaptive triggers over hidraw.
battery: get_battery from power_supply.
Everything here is undone on close (4.5, user rule: the pad goes back to
its default when GPCWindows closes).
"""
