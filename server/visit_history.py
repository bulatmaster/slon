"""Browser-style visit history shared by clients of one tmux session."""

import json

OPTION = '@slon_history'


def read(tmux, session, current, available):
    available = set(available)
    try:
        items, index = json.loads(tmux('show-options', '-qv', '-t', session, OPTION))
        if not isinstance(items, list) or type(index) is not int or not 0 <= index < len(items):
            raise ValueError
        if not all(isinstance(item, str) for item in items):
            raise ValueError
    except (ValueError, TypeError):
        items, index = [], -1
        try:
            recent = json.loads(tmux('show-options', '-qv', '-t', session, '@agent_recent_windows'))
            if isinstance(recent, list):
                items = [item for item in reversed(recent)
                         if isinstance(item, str) and item in available][-100:]
                index = len(items) - 1
        except ValueError:
            pass
    if current in available and (index == -1 or items[index] != current):
        items = (items[:index + 1] + [current])[-100:]
        index = len(items) - 1
    return items, index


def target(items, index, available, direction):
    available = set(available)
    return next((i for i in range(index + direction, -1 if direction < 0 else len(items), direction)
                 if 0 <= i < len(items) and items[i] in available), None)


def buttons(items, index, available):
    return {name: target(items, index, available, direction) is not None
            for name, direction in [('back', -1), ('forward', 1)]}


def save(tmux, session, items, index):
    tmux('set-option', '-t', session, OPTION, json.dumps([items, index]))


def observe(tmux, session, current, available):
    if current in available:
        save(tmux, session, *read(tmux, session, current, available))


def move(tmux, session, current, available, direction, prepare):
    items, index = read(tmux, session, current, available)
    next_index = target(items, index, available, direction)
    if next_index is None:
        return
    window = items[next_index]
    prepare(window)
    # Set the cursor before selecting so the session-window-changed hook
    # recognizes this as traversal and preserves the forward path.
    tmux('set-option', '-t', session, OPTION, json.dumps([items, next_index]),
         ';', 'select-window', '-t', session + ':' + window)
