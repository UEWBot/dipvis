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
Sitemap definitions for the Diplomacy Tournament Visualiser.
"""

from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from tournament.models import Round, Tournament


class PublicPageSitemap(Sitemap):
    """Static pages that are open to all visitors."""

    def items(self):
        return ['index']

    def location(self, item):
        return reverse(item)


class TournamentSitemap(Sitemap):
    """Detail pages for published tournaments."""

    def items(self):
        return Tournament.objects.filter(is_published=True)


class RoundSitemap(Sitemap):
    """Detail pages for rounds of published tournaments."""

    def items(self):
        return Round.objects.filter(tournament__is_published=True)


sitemaps = {
    'pages': PublicPageSitemap,
    'tournaments': TournamentSitemap,
    'rounds': RoundSitemap,
}
