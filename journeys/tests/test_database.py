"""Rules the database itself keeps, the same on SQLite and on MySQL (the planner's database inside the Hub)."""

from django.db import IntegrityError, transaction
from django.test import TestCase

from journeys.models import Place

from .factories import place


class PlaceSourceIdTests(TestCase):
    def test_one_place_per_source_id(self):
        place("Brisbane Airport", Place.Kind.AIRPORT, -27.38, 153.12, source="osm", source_id="n123")
        with self.assertRaises(IntegrityError), transaction.atomic():
            place("Brisbane Airport again", Place.Kind.AIRPORT, -27.38, 153.12, source="osm", source_id="n123")

    def test_the_same_id_from_another_source_is_fine(self):
        place("Brisbane Airport", Place.Kind.AIRPORT, -27.38, 153.12, source="osm", source_id="n123")
        place("Brisbane Airport", Place.Kind.AIRPORT, -27.38, 153.12, source="geonames", source_id="n123")
        self.assertEqual(Place.objects.filter(source_id="n123").count(), 2)

    def test_places_added_by_hand_have_no_id_and_never_clash(self):
        for i in range(3):
            place(f"My hotel {i}", Place.Kind.AIRPORT, -27.4, 153.0, source="manual", source_id="")
        self.assertEqual(Place.objects.filter(source="manual", source_id="").count(), 3)
