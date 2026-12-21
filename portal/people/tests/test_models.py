from datetime import date

import pytest
from django.db import IntegrityError, transaction

from portal.core.models import AuditEntry
from portal.people.models import DepartmentMembership
from portal.people.services import create_person, update_person


def test_display_name(person):
    assert person.display_name == "Mia Muster"


def test_department_membership_constraint(person, turnen):
    with pytest.raises(IntegrityError), transaction.atomic():
        DepartmentMembership.objects.create(
            person=person, department=turnen, joined_on=date(2022, 1, 1), left_on=date(2021, 1, 1)
        )


@pytest.mark.django_db
def test_create_and_update_person_are_audited():
    created = create_person({"first_name": "Lena", "last_name": "Test", "city": "Musterstadt"}, by=None)
    assert AuditEntry.objects.filter(person_id=created.pk, action="person_create").exists()
    update_person(created, {"city": "Neustadt", "last_name": "Ignoriert"}, by=None, fields=("city",))
    created.refresh_from_db()
    assert created.city == "Neustadt"
    assert created.last_name == "Test"
    entry = AuditEntry.objects.get(person_id=created.pk, action="person_update")
    assert "Neustadt" in str(entry.changes)
