"""Reihenfolge der Demo-Seeder anderer Apps (``people.demo.register`` mit ``phase``)."""

from portal.people import demo


def test_seeders_run_by_phase_then_registration_order(monkeypatch):
    monkeypatch.setattr(demo, "_seeders", [])
    calls: list[str] = []

    def seeder(name):
        return lambda departments, persons: calls.append(name)

    late, default, middle, default_too = seeder("late"), seeder("default"), seeder("middle"), seeder("default too")
    demo.register(late, phase=2)
    demo.register(default)
    demo.register(middle, phase=1)
    demo.register(default_too)
    demo.register(default, phase=5)  # doppelt zählt einmal
    demo.run({}, {})
    assert calls == ["default", "default too", "middle", "late"]
