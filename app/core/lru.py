"""Process-local LRU bounded by payload bytes and entry count."""

from collections import OrderedDict

from app.core.metrics import CACHE_BYTES, CACHE_EVICTIONS


class PayloadLRU:
    def __init__(self, layer, budget=12 << 20, capacity=1024, item_limit=512 << 10):
        self.entries = OrderedDict()
        self.size = 0
        self.budget = budget
        self.capacity = capacity
        self.item_limit = item_limit
        self.bytes = CACHE_BYTES.labels(layer)
        self.evicted = CACHE_EVICTIONS.labels(layer)

    def __contains__(self, key):
        return key in self.entries

    def __getitem__(self, key):
        value = self.entries[key][0]
        self.entries.move_to_end(key)
        return value

    def get(self, key, default=None):
        return self[key] if key in self else default

    def pop(self, key, default=None):
        value, weight = self.entries.pop(key, (default, 0))
        if weight:
            self.size -= weight
            self.bytes.set(self.size)
        return value

    def clear(self):
        self.entries.clear()
        self.size = 0
        self.bytes.set(0)

    def put(self, key, value, weight):
        self.pop(key)
        if weight > min(self.budget, self.item_limit):
            return
        while self.size + weight > self.budget or len(self.entries) >= self.capacity:
            _, (_, removed) = self.entries.popitem(last=False)
            self.size -= removed
            self.evicted.inc()
        self.entries[key] = (value, weight)
        self.size += weight
        self.bytes.set(self.size)
