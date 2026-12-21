from portal.club.context_processors import club as club_context
from portal.club.models import Club, Department
from portal.club.services import is_multi_department, single_department


def test_load_creates_singleton(db):
    assert Club.load().pk == 1
    assert Club.load().name == "Mein Verein"
    assert Club.objects.count() == 1


def test_single_department_mode(db):
    turnen = Department.objects.create(name="Turnen")
    assert single_department() == turnen
    assert is_multi_department() is False
    Department.objects.create(name="Leichtathletik")
    assert single_department() is None
    assert is_multi_department() is True


def test_inactive_department_does_not_count(db):
    turnen = Department.objects.create(name="Turnen")
    Department.objects.create(name="Alt", is_active=False)
    assert single_department() == turnen


def test_context_processor(rf, db):
    ctx = club_context(rf.get("/"))
    assert ctx["club"].pk == 1 and ctx["multi_department"] is False
