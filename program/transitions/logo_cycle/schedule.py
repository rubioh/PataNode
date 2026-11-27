"""Which logo comes next in a Logo Cycle, and with which effect.

No GL and no Qt here, so the ordering rules are testable on their own.

A cycle walks through *partners* (groups), not files: every turn shows one
partner, using one of that partner's logos. A partner with four logo variants
therefore gets the same airtime as a partner with one.
"""

import random


class LogoSchedule:
    """
    groups         [(name, [paths])], as image_asset.list_groups returns
    shuffle        partners in random order, a full round before any repeats,
                   and never the same partner twice in a row
    random_variant pick a partner's logo at random (never the one shown last
                   time for that partner) instead of rotating through them
    """

    def __init__(self, groups, shuffle=True, random_variant=False, rng=None):
        self.groups = [(name, list(paths)) for name, paths in groups if paths]
        self.shuffle = shuffle
        self.random_variant = random_variant
        self.rng = rng or random.Random()

        self._queue = []
        self._last_group = None
        self._next_variant = {name: 0 for name, _ in self.groups}
        self._last_variant = {}

    def __bool__(self):
        return bool(self.groups)

    def _refill(self):
        order = list(range(len(self.groups)))
        if self.shuffle:
            self.rng.shuffle(order)
            # A new round must not start with the partner that ended the last.
            if len(order) > 1 and order[0] == self._last_group:
                swap = self.rng.randrange(1, len(order))
                order[0], order[swap] = order[swap], order[0]
        self._queue = order

    def _pickVariant(self, name, paths):
        if len(paths) == 1:
            return 0
        if self.random_variant:
            last = self._last_variant.get(name)
            choices = [i for i in range(len(paths)) if i != last]
            return self.rng.choice(choices)
        index = self._next_variant[name] % len(paths)
        self._next_variant[name] = index + 1
        return index

    def next(self):
        """(group name, image path) to show next, or None with no images."""
        if not self.groups:
            return None
        if not self._queue:
            self._refill()

        group = self._queue.pop(0)
        self._last_group = group
        name, paths = self.groups[group]
        variant = self._pickVariant(name, paths)
        self._last_variant[name] = variant
        return name, paths[variant]


def parse_effects(text, mode_names):
    """Effect indices from "all", or a list of numbers and/or names separated
    by commas or spaces ("zoom, 3 dissolve"). Unknown entries are ignored;
    nothing valid means all of them."""
    everything = list(range(len(mode_names)))
    text = str(text).strip().lower()
    if not text or text == "all":
        return everything

    chosen = []
    for token in text.replace(",", " ").split():
        if token in mode_names:
            index = mode_names.index(token)
        else:
            try:
                index = int(float(token))
            except ValueError:
                continue
        if 0 <= index < len(mode_names) and index not in chosen:
            chosen.append(index)

    return chosen or everything
