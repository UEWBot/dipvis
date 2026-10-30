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
Form template Tests for the Diplomacy Tournament Visualiser.
"""
import re
import uuid
from types import SimpleNamespace

from django import forms
from django.template.loader import render_to_string
from django.test import SimpleTestCase


def assert_aria_describedby_targets_exist(testcase, html):
    """Check that every aria-describedby in html refers to an element that exists."""
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    for value in re.findall(r'aria-describedby="([^"]+)"', html):
        for target in value.split():
            testcase.assertIn(target, ids, f'aria-describedby target {target} is missing')


class GetSevenFormMixin:
    # Attributes used by rounds/get_seven.html
    all_standbys_needed = False
    sitters = 0
    doubles = 0
    standbys = 0


class HiddenFieldForm(GetSevenFormMixin, forms.Form):
    hidden_value = forms.IntegerField(widget=forms.HiddenInput())
    name = forms.CharField()


class HelpTextForm(GetSevenFormMixin, forms.Form):
    name = forms.CharField(help_text='Some help')


# Templates that render a form field-by-field, with the extra context they need
FIELD_TEMPLATES = {
    'backstabbr/enter_url.html': {},
    'rounds/get_seven.html': {'tournament': SimpleNamespace(id=1),
                              'round': SimpleNamespace(number=1),
                              'playing': 7,
                              'standbys': 0},
    'games/vote.html': {'tournament': SimpleNamespace(id=1),
                        'game': SimpleNamespace(name='G1', final_year=1905),
                        'player_count': 3},
    'tournaments/player_entry.html': {'tournament': SimpleNamespace(id=1),
                                      'uuid': uuid.uuid4(),
                                      'prefs_list': []},
}


def render_field_template(template, form, **extra):
    return render_to_string(template, {'form': form, **FIELD_TEMPLATES[template], **extra})


class HiddenFieldTemplateTests(SimpleTestCase):
    """Templates that render a form field-by-field should handle hidden fields."""

    def _check(self, template, **extra):
        form = HiddenFieldForm({'hidden_value': 'not-a-number', 'name': 'Name'})
        self.assertFalse(form.is_valid())
        html = render_field_template(template, form, **extra)
        # The hidden field should be present, but without a label
        self.assertEqual(html.count('name="hidden_value"'), 1)
        self.assertNotIn('for="id_hidden_value"', html)
        # Its error should identify the field
        self.assertEqual(html.count('Enter a whole number.'), 1)
        self.assertIn('(Hidden field hidden_value) Enter a whole number.', html)
        # The visible field should still be rendered with its label
        self.assertIn('name="name"', html)
        self.assertIn('<label for="id_name">', html)

    def test_enter_url(self):
        self._check('backstabbr/enter_url.html')

    def test_get_seven(self):
        self._check('rounds/get_seven.html')

    def test_vote(self):
        for concession in [False, True]:
            with self.subTest(concession=concession):
                self._check('games/vote.html', concession=concession)

    def test_player_entry(self):
        self._check('tournaments/player_entry.html')


class HelpTextTemplateTests(SimpleTestCase):
    """Templates that render a form field-by-field should show help text, linked to its field."""

    def test_help_text(self):
        for template in FIELD_TEMPLATES:
            with self.subTest(template=template):
                html = render_field_template(template, HelpTextForm())
                self.assertInHTML('<span class="helptext" id="id_name_helptext">Some help</span>', html)
                self.assertIn('aria-describedby="id_name_helptext"', html)
                assert_aria_describedby_targets_exist(self, html)

    def test_errors_linked(self):
        for template in FIELD_TEMPLATES:
            with self.subTest(template=template):
                form = HelpTextForm({'name': ''})
                self.assertFalse(form.is_valid())
                html = render_field_template(template, form)
                self.assertIn('id_name_error', html)
                assert_aria_describedby_targets_exist(self, html)


class EmptyFormsetTemplateTests(SimpleTestCase):
    """Pages with formsets should explain when there is nothing to enter."""

    def test_empty_messages(self):
        tournament = SimpleNamespace(id=1, pk=1)
        round_ = SimpleNamespace(number=1)
        no_players = 'No players are registered for this tournament.'
        cases = [
            ('tournament_players/payments.html', {}, no_players),
            ('tournaments/enter_handicaps.html', {}, no_players),
            ('tournaments/enter_prefs.html', {}, no_players),
            ('tournaments/enter_scores.html', {}, no_players),
            ('tournaments/enter_ranks.html', {'post_url': '/', 'empty_message': 'No teams.'}, 'No teams.'),
            ('rounds/create_games.html', {'round': round_}, 'There are no games to create in this round.'),
            ('rounds/seeded_games.html', {'round': round_}, 'There are no games in this round.'),
        ]
        for template, extra, message in cases:
            with self.subTest(template=template):
                formset = forms.formset_factory(HelpTextForm, extra=0)()
                html = render_to_string(template, {'tournament': tournament, 'formset': formset, **extra})
                self.assertIn(f'<p>{message}</p>', html)
                self.assertNotIn('<table', html)
                self.assertNotIn('<input type="submit"', html)

    def test_no_awards(self):
        html = render_to_string('tournaments/awards_form.html',
                                {'tournament': SimpleNamespace(id=1), 'award_formsets': []})
        self.assertIn('<p>This tournament has no awards.</p>', html)
        self.assertNotIn('<input type="submit"', html)
