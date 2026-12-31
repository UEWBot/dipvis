# Diplomacy Tournament Visualiser
# Copyright (C) 2026 Chris Brand
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""
Sitemap Tests for the Diplomacy Tournament Visualiser.
"""

import datetime as dt
from urllib.parse import urlparse
from xml.etree import ElementTree

from django.test import TestCase
from django.urls import reverse

from tournament.models import (G_SCORING_SYSTEMS, R_SCORING_SYSTEMS,
                               T_SCORING_SYSTEMS, DrawSecrecy, Round,
                               Tournament)

SITEMAP_NS = 'http://www.sitemaps.org/schemas/sitemap/0.9'
SITEMAP_URL_NAME = 'django.contrib.sitemaps.views.sitemap'


class SitemapTests(TestCase):
    """Test the sitemap for public pages."""

    @classmethod
    def setUpTestData(cls):
        today = dt.date.today()
        common = {
            'start_date': today,
            'end_date': today,
            'round_scoring_system': R_SCORING_SYSTEMS[0].name,
            'tournament_scoring_system': T_SCORING_SYSTEMS[0].name,
            'draw_secrecy': DrawSecrecy.SECRET,
        }
        cls.published = Tournament.objects.create(
            name='Published Tournament', is_published=True, **common)
        cls.unpublished = Tournament.objects.create(
            name='Unpublished Tournament', is_published=False, **common)
        start = dt.datetime.combine(
            today, dt.time(hour=8, tzinfo=dt.timezone.utc))
        cls.published_round = Round.objects.create(
            tournament=cls.published,
            scoring_system=G_SCORING_SYSTEMS[0].name,
            dias=False,
            start=start,
        )
        cls.unpublished_round = Round.objects.create(
            tournament=cls.unpublished,
            scoring_system=G_SCORING_SYSTEMS[0].name,
            dias=False,
            start=start,
        )

    def _get_sitemap(self):
        return self.client.get(reverse(SITEMAP_URL_NAME), secure=True)

    def _get_paths(self, response):
        root = ElementTree.fromstring(response.content)
        self.assertEqual(root.tag, f'{{{SITEMAP_NS}}}urlset')
        return [urlparse(loc.text).path for loc in
                root.findall(f'{{{SITEMAP_NS}}}url/{{{SITEMAP_NS}}}loc')]

    def test_url_content_type_and_xml(self):
        self.assertEqual(reverse(SITEMAP_URL_NAME), '/sitemap.xml')
        response = self._get_sitemap()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/xml')
        self._get_paths(response)

    def test_sitemap_contains_only_public_pages(self):
        paths = self._get_paths(self._get_sitemap())
        expected = {
            reverse('index'),
            self.published.get_absolute_url(),
            self.published_round.get_absolute_url(),
        }
        self.assertEqual(set(paths), expected)
        self.assertEqual(len(paths), len(expected))

    def test_unpublished_tournament_and_round_are_excluded(self):
        paths = self._get_paths(self._get_sitemap())
        self.assertNotIn(self.unpublished.get_absolute_url(), paths)
        self.assertNotIn(self.unpublished_round.get_absolute_url(), paths)

    def test_sitemap_urls_are_publicly_accessible(self):
        for path in (reverse('index'), self.published.get_absolute_url(),
                     self.published_round.get_absolute_url()):
            response = self.client.get(path, secure=True)
            self.assertEqual(response.status_code, 200, path)

    def test_admin_and_account_urls_are_excluded(self):
        paths = self._get_paths(self._get_sitemap())
        for path in paths:
            self.assertFalse(path.startswith('/admin/'), path)
            self.assertFalse(path.startswith('/accounts/'), path)
            self.assertFalse(path.startswith('/api/'), path)
