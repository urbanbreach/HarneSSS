# Steering and follow-up queues

HarneSSS keeps two independent bounded prompt queues:

- **Steering** — Enter while a turn is active; `UiSettings.steering_all` (default
  `false`) chooses one-at-a-time vs. combined delivery.
- **Follow-up** — Alt+Enter while a turn is active; `UiSettings.follow_up_all`
  (default `false`) chooses one-at-a-time vs. combined delivery.

Drain order is steering first, then follow-up. Each queue is consumed by its own
mode; an `all` steering delivery does not consume queued follow-ups, and a
follow-up wait starts only after the steering queue is empty.

## Visibility and restoration

- Footer renders separate steering/follow-up counts (or a combined total) and
  the Alt+Up hint.
- Submit notices distinguish `steering message queued`, `follow-up queued`, and
  `follow-up queued`.
- Alt+Up and cancellation restore all queued steering then follow-up messages to
  the editor in order and show the existing restore notice.
- The queue total is bounded by `MAX_QUEUED_PROMPTS`; overflow reports
  `queue is full`.

## Settings

`tui.json` persists `steering_all` and `follow_up_all` (mode 0600, atomic
replacement). The settings panel exposes both toggles through the menu.

## Verification

```sh
blood check --all-errors
blood test app/ui/ui_tests.blood app/ui/run_tests.blood app/ui/settings_tests.blood
```

Covered cases:

- Enter vs. Alt+Enter routing, notices, and ordered restoration.
- One-at-a-time steering drain, combined steering drain, and combined follow-up
  drain through `resume_queued`.
- Independent queue pop/take helpers and cancellation restoration.
- Settings decode/save round trip for both queue modes.
