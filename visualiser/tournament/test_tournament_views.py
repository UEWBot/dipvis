# Diplomacy Tournament Visualiser
# Copyright (C) 2019 Chris Brand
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

import json
import uuid
import warnings
import datetime as dt
from unittest.mock import PropertyMock, patch
from urllib.parse import urlencode

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from tournament.circuits import Circuit
from tournament.diplomacy import GameSet, GreatPower
from tournament.models import (G_SCORING_SYSTEMS, NO_SCORING_SYSTEM_STR,
                               R_SCORING_SYSTEMS, Award, AwardRecipient,
                               CentreCount, DBNCoverage,
                               DrawProposal, DrawSecrecy, Game, GamePlayer,
                               PowerAssignMethods, Preference, Round,
                               RoundPlayer, Seasons, ScoringVisibility,
                               SeederBias, Series, Team,
                               Tournament, TournamentAward, TournamentPlayer)
from tournament.players import Player


@override_settings(HOSTNAME='example.com')
class TournamentViewTests(TestCase):
    fixtures = ['game_sets.json']

    @classmethod
    def setUpTestData(cls):
        # Easy access to all the GreatPowers
        cls.austria = GreatPower.objects.get(abbreviation='A')
        cls.england = GreatPower.objects.get(abbreviation='E')
        cls.france = GreatPower.objects.get(abbreviation='F')
        cls.germany = GreatPower.objects.get(abbreviation='G')
        cls.italy = GreatPower.objects.get(abbreviation='I')
        cls.russia = GreatPower.objects.get(abbreviation='R')
        cls.turkey = GreatPower.objects.get(abbreviation='T')

        # A regular user with no special permissions or ownership
        cls.USERNAME1 = 'regular'
        cls.PWORD1 = 'CleverPassword'
        cls.u1 = User.objects.create_user(username=cls.USERNAME1, password=cls.PWORD1)
        cls.u1.save()

        # A superuser
        cls.USERNAME2 = 'superuser'
        cls.PWORD2 = 'L33tPw0rd'
        u2 = User.objects.create_user(username=cls.USERNAME2,
                                      password=cls.PWORD2,
                                      is_superuser=True)
        u2.save()

        # A user who is a manager of a tournament (t2)
        # We give managers the appropriate permissions
        cls.USERNAME3 = 'manager'
        cls.PWORD3 = 'MyPassword'
        cls.u3 = User.objects.create_user(username=cls.USERNAME3,
                                          password=cls.PWORD3)
        perm = Permission.objects.get(name='Can change round')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can change round player')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can add preference')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can add tournament player')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can change tournament player')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can add team')
        cls.u3.user_permissions.add(perm)
        perm = Permission.objects.get(name='Can add seeder bias')
        cls.u3.user_permissions.add(perm)
        cls.u3.save()

        # Some Players
        cls.p1 = Player.objects.create(first_name='Angela',
                                       last_name='Ampersand',
                                       email='a.ampersand@example.com')
        cls.p2 = Player.objects.create(first_name='Bobby',
                                       last_name='Bandersnatch')
        # One with a really long name
        cls.p3 = Player.objects.create(first_name='Cassandra'.ljust(Player._meta.get_field('first_name').max_length, '.'),
                                       last_name='Cucumber'.ljust(Player._meta.get_field('last_name').max_length, '.'))
        p4 = Player.objects.create(first_name='Derek',
                                   last_name='Dromedary')
        p5 = Player.objects.create(first_name='Ethel',
                                   last_name='Elephant')
        p6 = Player.objects.create(first_name='Frank',
                                   last_name='Frankfurter')
        p7 = Player.objects.create(first_name='Georgette',
                                   last_name='Grape')
        p8 = Player.objects.create(first_name='Harry',
                                   last_name='Heffalump')
        p9 = Player.objects.create(first_name='Iris',
                                   last_name='Ignoramus')
        p10 = Player.objects.create(first_name='Jake',
                                    last_name='Jalopy')
        # Player that is also u3 (manager of t2)
        cls.p11 = Player.objects.create(first_name='Kathryn',
                                        last_name='Krispy',
                                        user=cls.u3)

        # A few awards
        cls.a1 = Award.objects.create(name='Longest Hair',
                                      description='Player whose hair is longer than the rest')
        cls.a2 = Award.objects.create(name='Greenest Shirt',
                                      description='Player with the greenest shirt')
        cls.a3 = Award.objects.create(name='Best Russia',
                                      description='Player who got the best result playing Russia',
                                      power=cls.russia)
        # This one should not be associated with any Tournament
        cls.a4 = Award.objects.create(name='Whitest Teeth',
                                      description='Player whose teeth are whiter than the rest')

        today = dt.date.today()
        # Published Tournament, so it's visible to all
        # Ongoing, one round
        cls.t1 = Tournament.objects.create(name='t1',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           is_published=True)
        TournamentAward.objects.bulk_create([TournamentAward(tournament=cls.t1, award=award)
                              for award in (cls.a1, cls.a2, cls.a3)])
        cls.t1.save()
        Round.objects.create(tournament=cls.t1,
                             start=dt.datetime.combine(cls.t1.start_date,
                                                       dt.time(hour=8,
                                                               tzinfo=dt.timezone.utc)),
                             scoring_system=G_SCORING_SYSTEMS[0].name,
                             dias=True)
        # Pre-generate a UUID for player prefs
        cls.tp11 = TournamentPlayer.objects.create(player=cls.p1,
                                                   tournament=cls.t1,
                                                   uuid_str=str(uuid.uuid4()))
        tp = TournamentPlayer.objects.create(player=cls.p3,
                                             tournament=cls.t1)

        # Unpublished Tournament, with a manager (u3)
        cls.t2 = Tournament.objects.create(name='t2',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=NO_SCORING_SYSTEM_STR,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           power_assignment=PowerAssignMethods.PREFERENCES,
                                           is_published=False)
        cls.r21 = Round.objects.create(tournament=cls.t2,
                                       start=dt.datetime.combine(cls.t2.start_date,
                                                                 dt.time(hour=8,
                                                                         tzinfo=dt.timezone.utc)),
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=False)
        g21 = Game.objects.create(name='Game1',
                                  the_round=cls.r21,
                                  started_at=cls.r21.start,
                                  the_set=GameSet.objects.first(),
                                  is_finished=False,
                                  is_top_board=True)
        tp = TournamentPlayer.objects.create(player=cls.p1,
                                             tournament=cls.t2)
        # Explicitly call get_prefs_url() to generate a UUID
        tp.get_prefs_url()
        tp = TournamentPlayer.objects.create(player=cls.p3,
                                             tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p4,
                                             tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p5,
                                             tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p6,
                                             tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p7,
                                             tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p8,
                                             tournament=cls.t2)
        cls.tp29 = TournamentPlayer.objects.create(player=p9,
                                                   tournament=cls.t2)
        tp = TournamentPlayer.objects.create(player=p10,
                                             tournament=cls.t2)
        RoundPlayer.objects.create(player=cls.p1, the_round=cls.r21)
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r21)
        RoundPlayer.objects.create(player=p4, the_round=cls.r21)
        RoundPlayer.objects.create(player=p5, the_round=cls.r21)
        RoundPlayer.objects.create(player=p6, the_round=cls.r21)
        RoundPlayer.objects.create(player=p7, the_round=cls.r21)
        RoundPlayer.objects.create(player=p8, the_round=cls.r21)
        RoundPlayer.objects.create(player=p9, the_round=cls.r21)
        RoundPlayer.objects.create(player=p10, the_round=cls.r21)
        GamePlayer.objects.create(player=cls.p1, game=g21, power=cls.austria)
        GamePlayer.objects.create(player=cls.p3, game=g21, power=cls.england)
        GamePlayer.objects.create(player=p4, game=g21, power=cls.france)
        GamePlayer.objects.create(player=p5, game=g21, power=cls.germany)
        GamePlayer.objects.create(player=p6, game=g21, power=cls.italy)
        GamePlayer.objects.create(player=p7, game=g21, power=cls.russia)
        GamePlayer.objects.create(player=p8, game=g21, power=cls.turkey)
        CentreCount.objects.create(power=cls.austria, game=g21, year=1901, count=0)
        CentreCount.objects.create(power=cls.england, game=g21, year=1901, count=4)
        CentreCount.objects.create(power=cls.france, game=g21, year=1901, count=5)
        CentreCount.objects.create(power=cls.germany, game=g21, year=1901, count=5)
        CentreCount.objects.create(power=cls.italy, game=g21, year=1901, count=6)
        CentreCount.objects.create(power=cls.russia, game=g21, year=1901, count=7)
        CentreCount.objects.create(power=cls.turkey, game=g21, year=1901, count=5)
        cls.t2.managers.add(cls.u3)

        # Unpublished Tournament, without a manager
        cls.t3 = Tournament.objects.create(name='t3',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           is_published=False)

        # Published Tournament, without a manager, but not editable
        # One round, tournament complete
        cls.t4 = Tournament.objects.create(name='t4',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           is_published=True,
                                           editable=False)
        cls.r41 = Round.objects.create(tournament=cls.t4,
                                       start=dt.datetime.combine(cls.t4.start_date,
                                                                 dt.time(hour=16,
                                                                         tzinfo=dt.timezone.utc)),
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       is_finished=True,
                                       dias=False)
        g41 = Game.objects.create(name='Game1',
                                  the_round=cls.r41,
                                  started_at=cls.r41.start,
                                  the_set=GameSet.objects.first(),
                                  is_finished=True)
        g42 = Game.objects.create(name='Game2',
                                  the_round=cls.r41,
                                  started_at=cls.r41.start,
                                  the_set=GameSet.objects.first(),
                                  is_finished=True)
        cls.tp41 = TournamentPlayer.objects.create(player=cls.p1,
                                                   tournament=cls.t4,
                                                   uuid_str=str(uuid.uuid4()))
        tp = TournamentPlayer.objects.create(player=cls.p3,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p4,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p5,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p6,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p7,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p8,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p9,
                                             tournament=cls.t4)
        tp = TournamentPlayer.objects.create(player=p10,
                                             tournament=cls.t4)
        RoundPlayer.objects.create(player=cls.p1, the_round=cls.r41)
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r41)
        RoundPlayer.objects.create(player=p4, the_round=cls.r41)
        RoundPlayer.objects.create(player=p5, the_round=cls.r41)
        RoundPlayer.objects.create(player=p6, the_round=cls.r41)
        RoundPlayer.objects.create(player=p7, the_round=cls.r41)
        RoundPlayer.objects.create(player=p8, the_round=cls.r41)
        RoundPlayer.objects.create(player=p9, the_round=cls.r41)
        RoundPlayer.objects.create(player=p10, the_round=cls.r41)
        GamePlayer.objects.create(player=cls.p1, game=g41, power=cls.austria)
        GamePlayer.objects.create(player=cls.p3, game=g41, power=cls.england)
        GamePlayer.objects.create(player=p4, game=g41, power=cls.france)
        GamePlayer.objects.create(player=p5, game=g41, power=cls.germany)
        GamePlayer.objects.create(player=p6, game=g41, power=cls.italy)
        GamePlayer.objects.create(player=p7, game=g41, power=cls.russia)
        GamePlayer.objects.create(player=p8, game=g41, power=cls.turkey)
        GamePlayer.objects.create(player=p10, game=g42, power=cls.austria)
        GamePlayer.objects.create(player=p9, game=g42, power=cls.england)
        GamePlayer.objects.create(player=p8, game=g42, power=cls.france)
        GamePlayer.objects.create(player=p7, game=g42, power=cls.germany)
        GamePlayer.objects.create(player=p6, game=g42, power=cls.italy)
        GamePlayer.objects.create(player=p5, game=g42, power=cls.russia)
        GamePlayer.objects.create(player=p4, game=g42, power=cls.turkey)
        # Add CentreCounts for g41. Draw vote passed. A power on 1 SC, a power eliminated
        CentreCount.objects.create(power=cls.austria, game=g41, year=1901, count=0)
        CentreCount.objects.create(power=cls.england, game=g41, year=1901, count=4)
        CentreCount.objects.create(power=cls.france, game=g41, year=1901, count=5)
        CentreCount.objects.create(power=cls.germany, game=g41, year=1901, count=5)
        CentreCount.objects.create(power=cls.italy, game=g41, year=1901, count=6)
        CentreCount.objects.create(power=cls.russia, game=g41, year=1901, count=7)
        CentreCount.objects.create(power=cls.turkey, game=g41, year=1901, count=5)
        CentreCount.objects.create(power=cls.austria, game=g41, year=1902, count=0)
        CentreCount.objects.create(power=cls.england, game=g41, year=1902, count=7)
        CentreCount.objects.create(power=cls.france, game=g41, year=1902, count=8)
        CentreCount.objects.create(power=cls.germany, game=g41, year=1902, count=1)
        CentreCount.objects.create(power=cls.italy, game=g41, year=1902, count=5)
        CentreCount.objects.create(power=cls.russia, game=g41, year=1902, count=8)
        CentreCount.objects.create(power=cls.turkey, game=g41, year=1902, count=5)
        dp = DrawProposal.objects.create(game=g41,
                                         year=1903,
                                         season=Seasons.SPRING,
                                         passed=True,
                                         proposer=cls.france)
        dp.drawing_powers.add(cls.england)
        dp.drawing_powers.add(cls.france)
        dp.drawing_powers.add(cls.italy)
        dp.drawing_powers.add(cls.russia)
        dp.drawing_powers.add(cls.turkey)
        # Add CentreCounts for g42 - solo for Russia. Austria eliminated
        CentreCount.objects.create(power=cls.austria, game=g42, year=1901, count=4)
        CentreCount.objects.create(power=cls.england, game=g42, year=1901, count=4)
        CentreCount.objects.create(power=cls.france, game=g42, year=1901, count=5)
        CentreCount.objects.create(power=cls.germany, game=g42, year=1901, count=5)
        CentreCount.objects.create(power=cls.italy, game=g42, year=1901, count=4)
        CentreCount.objects.create(power=cls.russia, game=g42, year=1901, count=8)
        CentreCount.objects.create(power=cls.turkey, game=g42, year=1901, count=4)
        CentreCount.objects.create(power=cls.austria, game=g42, year=1902, count=2)
        CentreCount.objects.create(power=cls.england, game=g42, year=1902, count=3)
        CentreCount.objects.create(power=cls.france, game=g42, year=1902, count=5)
        CentreCount.objects.create(power=cls.germany, game=g42, year=1902, count=4)
        CentreCount.objects.create(power=cls.italy, game=g42, year=1902, count=4)
        CentreCount.objects.create(power=cls.russia, game=g42, year=1902, count=13)
        CentreCount.objects.create(power=cls.turkey, game=g42, year=1902, count=3)
        CentreCount.objects.create(power=cls.austria, game=g42, year=1903, count=0)
        CentreCount.objects.create(power=cls.england, game=g42, year=1903, count=2)
        CentreCount.objects.create(power=cls.france, game=g42, year=1903, count=5)
        CentreCount.objects.create(power=cls.germany, game=g42, year=1903, count=3)
        CentreCount.objects.create(power=cls.italy, game=g42, year=1903, count=4)
        CentreCount.objects.create(power=cls.russia, game=g42, year=1903, count=19)
        CentreCount.objects.create(power=cls.turkey, game=g42, year=1903, count=1)

        # Hopefully this isn't the pk for any Tournament
        cls.INVALID_T_PK = 99999

    def test_index(self):
        response = self.client.get(reverse('index'),
                                   secure=True)
        self.assertTemplateUsed(response, 'tournaments/index.html')
        # Check that we get the right tournaments listed
        self.assertContains(response, 't1 ')  # Published
        self.assertNotContains(response, 't2 ')  # Unpublished
        self.assertNotContains(response, 't3 ')  # Unpublished
        self.assertContains(response, 't4 ')  # Published

    def test_index_superuser(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('index'),
                                   secure=True)
        # Check that we get the right tournaments listed
        self.assertContains(response, 't1 ')  # Published
        self.assertContains(response, 't2 ')  # Unpublished
        self.assertContains(response, 't3 ')  # Unpublished
        self.assertContains(response, 't4 ')  # Published

    def test_index_manager(self):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('index'),
                                   secure=True)
        # Check that we get the right tournaments listed
        self.assertContains(response, 't1 ')  # Published
        self.assertContains(response, 't2 ')  # Unpublished, manager
        self.assertNotContains(response, 't3 ')  # Unpublished
        self.assertContains(response, 't4 ')  # Published

    def test_index_in_progress_tournament_shows_current_round_link(self):
        # Mark a published, unfinished tournament as in progress by adding roll-call data.
        r = self.t1.round_set.first()
        rp = RoundPlayer.objects.create(player=self.p1, the_round=r)

        response = self.client.get(reverse('index'),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('tournament_round', args=(self.t1.pk,)))
        self.assertTemplateUsed(response, 'tournaments/index.html')

        # Cleanup
        rp.delete()

    def test_index_pagination_first_page(self):
        today = dt.date.today()
        extra_tournaments = []
        for i in range(30):
            extra_tournaments.append(
                Tournament.objects.create(name=f'pub-page-{i:02d}',
                                          start_date=today + dt.timedelta(days=i + 2),
                                          end_date=today + dt.timedelta(days=i + 3),
                                          round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                          tournament_scoring_system='Sum all round scores',
                                          draw_secrecy=DrawSecrecy.SECRET,
                                          is_published=True)
            )
        response = self.client.get(reverse('index'),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/index.html')
        self.assertEqual(response.context['page_obj'].number, 1)
        self.assertTrue(response.context['page_obj'].has_next())
        self.assertEqual(len(response.context['tournament_list']), 25)
        self.assertContains(response, 'Page 1 of 2')

        # Cleanup
        for tournament in extra_tournaments:
            tournament.delete()

    def test_index_pagination_second_page(self):
        today = dt.date.today()
        extra_tournaments = []
        for i in range(30):
            extra_tournaments.append(
                Tournament.objects.create(name=f'pub-page-{i:02d}',
                                          start_date=today + dt.timedelta(days=i + 2),
                                          end_date=today + dt.timedelta(days=i + 3),
                                          round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                          tournament_scoring_system='Sum all round scores',
                                          draw_secrecy=DrawSecrecy.SECRET,
                                          is_published=True)
            )
        response = self.client.get(f"{reverse('index')}?page=2",
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/index.html')
        self.assertEqual(response.context['page_obj'].number, 2)
        self.assertTrue(response.context['page_obj'].has_previous())
        self.assertFalse(response.context['page_obj'].has_next())
        self.assertEqual(len(response.context['tournament_list']), 7)
        self.assertContains(response, 'Page 2 of 2')

        # Cleanup
        for tournament in extra_tournaments:
            tournament.delete()

    def test_detail_invalid_tournament(self):
        self.assertFalse(Tournament.objects.filter(pk=self.INVALID_T_PK).exists())
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.INVALID_T_PK,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_detail_manager_wrong_tournament(self):
        """A manager can't see an unpublished tournament that isn't theirs"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t3.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_detail(self):
        """Don't have to be logged in to see a published tournament"""
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')

    def test_detail_regular_user(self):
        """Any user can see a published tournament"""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')

    def test_detail_superuser(self):
        """A superuser can see any tournament"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t3.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')

    def test_detail_superuser_finished(self):
        """Editable, finished tournament"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')

    def test_detail_manager(self):
        """A manager can see their unpublished tournament"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')

    def test_detail_handicap(self):
        """Check for link to handicaps page"""
        self.assertIs(False, self.t2.handicaps)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')
        self.assertNotContains(response, 'andicap')
        self.t2.handicaps = True
        self.t2.save()
        response = self.client.get(reverse('tournament_detail',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/detail.html')
        self.assertContains(response, 'andicap')
        # Cleanup
        self.t2.handicaps = False
        self.t2.save()

    def test_detail_optional_sections(self):
        """Detail page shows optional metadata sections when present"""
        t = self.t1

        old_wdr = t.wdr_tournament_id
        old_wdd = t.wdd_tournament_id
        old_draw_secrecy = t.draw_secrecy
        old_team_size = t.team_size

        series = Series.objects.create(name='Coverage Series')
        series.tournaments.add(t)
        circuit = Circuit.objects.create(name='Coverage Circuit',
                         start_date=t.start_date,
                         end_date=t.end_date,
                         scoring_system='Sum best 3 tournament percentiles')
        circuit.tournaments.add(t)

        dbn = DBNCoverage.objects.create(tournament=t,
                                         dbn_url='https://example.com/dbn-test',
                                         description='Round 1 Stream')

        t.draw_secrecy = DrawSecrecy.COUNTS
        t.team_size = 3
        t.save()

        # Make sure at least one listed team round number exists for rendering.
        r = t.round_set.first()
        r.is_team_round = True
        r.save(update_fields=['is_team_round'])

        t.wdr_tournament_id = 1234
        t.wdd_tournament_id = None
        t.save(update_fields=['wdr_tournament_id', 'wdd_tournament_id'])

        response = self.client.get(reverse('tournament_detail',
                                           args=(t.pk,)),
                                   secure=True)
        self.assertContains(response, 'View on WDR')
        self.assertContains(response, 'Part of the following series:')
        self.assertContains(response, 'Coverage Series')
        self.assertContains(response, 'Part of the following circuits:')
        self.assertContains(response, 'Coverage Circuit')
        self.assertContains(response, 'Counts of votes in favour of and against draws are revealed.')
        self.assertContains(response, 'Teams of 3 players')
        self.assertContains(response, 'Team round:')
        self.assertContains(response, 'Round 1 Stream')

        t.wdr_tournament_id = None
        t.wdd_tournament_id = 1234
        t.save(update_fields=['wdr_tournament_id', 'wdd_tournament_id'])

        response = self.client.get(reverse('tournament_detail',
                                           args=(t.pk,)),
                                   secure=True)
        self.assertContains(response, 'View on WDD')

        # Cleanup
        r.is_team_round = False
        r.save(update_fields=['is_team_round'])
        dbn.delete()
        circuit.delete()
        series.delete()
        t.wdr_tournament_id = old_wdr
        t.wdd_tournament_id = old_wdd
        t.draw_secrecy = old_draw_secrecy
        t.team_size = old_team_size
        t.save()

    def test_framesets(self):
        response = self.client.get(reverse('framesets',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_picker.html')

    def test_frameset_3x3(self):
        response = self.client.get(reverse('frameset_3x3',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_3x3.html')
        self.assertContains(response, '<!DOCTYPE html>')
        self.assertContains(response, '<iframe', count=10)
        self.assertNotContains(response, '<frameset')
        self.assertNotContains(response, '<frame ')

    def test_frameset_3_games(self):
        response = self.client.get(reverse('frameset_3_games',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_3_games.html')
        self.assertContains(response, '<iframe', count=5)

    def test_frameset_2_games(self):
        response = self.client.get(reverse('frameset_2_games',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_2_games.html')
        self.assertContains(response, '<iframe', count=4)

    def test_frameset_top_board(self):
        response = self.client.get(reverse('frameset_top_board',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_top_board.html')
        self.assertContains(response, '<iframe', count=7)

    def test_frameset_2x2(self):
        response = self.client.get(reverse('frameset_2x2',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_2x2.html')
        self.assertContains(response, '<iframe', count=5)

    def test_frameset_1x1(self):
        response = self.client.get(reverse('frameset_1x1',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/frameset_1x1.html')
        self.assertContains(response, '<iframe', count=2)

    def test_views(self):
        response = self.client.get(reverse('tournament_views',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/view.html')

    def test_views_finished(self):
        self.assertIs(True, self.t4.is_finished)
        response = self.client.get(reverse('tournament_views',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/view.html')

    def test_views_team(self):
        self.assertIsNone(self.t4.team_size)
        self.t4.team_size = 3
        self.t4.save()
        response = self.client.get(reverse('tournament_views',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/view.html')
        # Cleanup
        self.t4.team_size = None
        self.t4.save()

    def test_overview(self):
        response = self.client.get(reverse('tournament_overview',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')

    def test_overview2(self):
        response = self.client.get(reverse('tournament_overview_2',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')

    def test_overview3(self):
        response = self.client.get(reverse('tournament_overview_3',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')

    def test_scores(self):
        """Scores page for an in-progress Tournament"""
        self.assertIs(False, self.t1.handicaps)
        self.assertIs(True, self.t1.tournament_scoring_system_obj().uses_round_scores)
        self.assertEqual(ScoringVisibility.CURRENT, self.t1.scoring_visibility)
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, 'Current Scores')
        self.assertNotContains(response, 'Handicap')
        self.assertTemplateUsed(response, 'tournaments/scores.html')

    def test_scores_post(self):
        """Read-only pages only accept GET and HEAD"""
        url = reverse('tournament_scores', args=(self.t1.pk,))
        self.assertEqual(self.client.head(url, secure=True).status_code, 200)
        response = self.client.post(url, secure=True)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'GET, HEAD')

    def test_scores_uses_rank_override(self):
        self.tp11.calculated_rank = 2
        self.tp11.rank_override = 1
        self.tp11.save(update_fields=['calculated_rank', 'rank_override'])
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        row = next(row for row in response.context['scores']
                   if row['player'] == self.tp11)
        self.assertEqual(row['rank'], '1')

    def test_scores_old(self):
        """Scores page for an in-progress Tournament"""
        self.assertIs(True, self.t1.tournament_scoring_system_obj().uses_round_scores)
        self.assertEqual(ScoringVisibility.CURRENT, self.t1.scoring_visibility)
        self.t1.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t1.save()
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertTemplateUsed(response, 'tournaments/scores.html')
        # Cleanup
        self.t1.scoring_visibility = ScoringVisibility.CURRENT
        self.t1.save()

    def test_scores_old2(self):
        """Scores page for an in-progress Tournament"""
        self.assertIs(True, self.t4.tournament_scoring_system_obj().uses_round_scores)
        self.assertEqual(ScoringVisibility.CURRENT, self.t4.scoring_visibility)
        self.t4.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t4.save()
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertTemplateUsed(response, 'tournaments/scores.html')
        # Cleanup
        self.t4.scoring_visibility = ScoringVisibility.CURRENT
        self.t4.save()

    def test_scores_rounds_ordered_by_start_not_creation_order(self):
        """Rounds on the scores page should always be shown in start-time order."""
        today = dt.date.today()
        t = Tournament.objects.create(name='scores-ordering-test',
                                      start_date=today,
                                      end_date=today + dt.timedelta(hours=24),
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)

        # Create rounds in reverse chronological order to detect accidental reliance on creation order.
        late_round = Round.objects.create(tournament=t,
                                          start=dt.datetime.combine(t.start_date,
                                                                    dt.time(hour=16,
                                                                            tzinfo=dt.timezone.utc)),
                                          scoring_system=G_SCORING_SYSTEMS[0].name,
                                          dias=True,
                                          is_finished=True)
        early_round = Round.objects.create(tournament=t,
                                           start=dt.datetime.combine(t.start_date,
                                                                     dt.time(hour=8,
                                                                             tzinfo=dt.timezone.utc)),
                                           scoring_system=G_SCORING_SYSTEMS[0].name,
                                           dias=True,
                                           is_finished=True)

        tp = TournamentPlayer.objects.create(player=self.p2,
                                             tournament=t,
                                             score=10.0)
        rp_late = RoundPlayer.objects.create(player=self.p2,
                                             the_round=late_round,
                                             score=2.0,
                                             tournament_score=12.0)
        rp_early = RoundPlayer.objects.create(player=self.p2,
                                              the_round=early_round,
                                              score=1.0,
                                              tournament_score=10.0)

        response = self.client.get(reverse('tournament_scores',
                                           args=(t.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)

        rounds = response.context['rounds']
        self.assertEqual([r.pk for r in rounds], [early_round.pk, late_round.pk])

        score_rows = response.context['scores']
        row = next(r for r in score_rows if r['player'].pk == tp.pk)
        self.assertEqual(row['rounds'], [rp_early, rp_late])

        # Cleanup
        t.delete()

    def test_scores_no_rounds(self):
        """Scores page for an in-progress Tournament that doesn't use Rounds"""
        self.assertIs(True, self.t1.tournament_scoring_system_obj().uses_round_scores)
        rss = self.t1.round_scoring_system
        tss = self.t1.tournament_scoring_system
        self.t1.round_scoring_system = 'None'
        self.t1.tournament_scoring_system = 'Sum best 3 games in any rounds'
        self.t1.save()
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, 'Current Scores')
        self.assertTemplateUsed(response, 'tournaments/scores_no_round_scores.html')
        # Cleanup
        self.t1.roundscoring_system = rss
        self.t1.tournament_scoring_system = tss
        self.t1.save()

    def test_scores_no_rounds_finished_shows_final_gp_and_handicap(self):
        """No-round-scores template: finished heading, gp score row, and handicap value"""
        self.assertIs(True, self.t4.is_finished)
        self.assertIs(True, self.t4.tournament_scoring_system_obj().uses_round_scores)

        rss = self.t4.round_scoring_system
        tss = self.t4.tournament_scoring_system
        handicaps = self.t4.handicaps

        self.t4.round_scoring_system = NO_SCORING_SYSTEM_STR
        self.t4.tournament_scoring_system = 'Sum best 3 games in any rounds'
        self.t4.handicaps = True
        self.t4.save()

        gp = GamePlayer.objects.filter(game__the_round=self.r41).first()
        gp.score = 4.56
        gp.save(update_fields=['score'])

        tp = self.t4.tournamentplayer_set.filter(player=gp.player).first()
        tp.handicap = 12.34
        tp.save(update_fields=['handicap'])

        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertContains(response, 'Final Scores')
        self.assertContains(response, '4.56')
        self.assertContains(response, '12.34')
        self.assertTemplateUsed(response, 'tournaments/scores_no_round_scores.html')

        # Cleanup
        tp.handicap = 0.0
        tp.save(update_fields=['handicap'])
        self.t4.round_scoring_system = rss
        self.t4.tournament_scoring_system = tss
        self.t4.handicaps = handicaps
        self.t4.save()

    def test_scores_no_rounds_fallback_roundplayer_score(self):
        """No-round-scores template: roundplayer score shown when there are no gameplayers"""
        self.assertIs(True, self.t1.tournament_scoring_system_obj().uses_round_scores)

        rss = self.t1.round_scoring_system
        tss = self.t1.tournament_scoring_system

        self.t1.round_scoring_system = NO_SCORING_SYSTEM_STR
        self.t1.tournament_scoring_system = 'Sum best 3 games in any rounds'
        self.t1.save()

        tp = TournamentPlayer.objects.create(player=self.p2,
                                             tournament=self.t1)
        rp = RoundPlayer.objects.create(player=self.p2,
                                        the_round=self.t1.round_set.first(),
                                        game_count=0,
                                        score=1.23)

        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '1.23*')
        self.assertTemplateUsed(response, 'tournaments/scores_no_round_scores.html')

        # Cleanup
        rp.delete()
        tp.delete()
        self.t1.round_scoring_system = rss
        self.t1.tournament_scoring_system = tss
        self.t1.save()

    def test_scores_completed(self):
        """Scores page for a completed Tournament"""
        self.assertIs(False, self.t4.handicaps)
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertContains(response, 'Final Scores')
        self.assertNotContains(response, 'Handicap')

    def test_scores_with_sitter(self):
        """Scores page for a Tournament where somebody sat out a round"""
        # Add a sitting-out player
        tp = TournamentPlayer.objects.create(player=self.p2,
                                             tournament=self.t4)
        rp = RoundPlayer.objects.create(player=self.p2, the_round=self.r41, game_count=0)
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertContains(response, 'Final Scores')
        rp.delete()
        tp.delete()

    def test_scores_handicap(self):
        """Scores page for an in-progress Tournament with handicaps"""
        self.assertIs(False, self.t1.handicaps)
        self.t1.handicaps = True
        self.t1.save()
        tp = self.t1.tournamentplayer_set.first()
        self.assertEqual(tp.handicap, 0.0)
        tp.handicap = 123.0
        tp.save()
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, 'Handicap')
        self.assertNotContains(response, '123.0')
        # Clean up
        self.t1.handicaps = False
        self.t1.save()
        tp.handicap = 0.0
        tp.save()

    def test_scores_completed_handicap(self):
        """Scores page for a completed Tournament with handicaps"""
        self.assertIs(False, self.t4.handicaps)
        self.t4.handicaps = True
        self.t4.save()
        tp = self.t4.tournamentplayer_set.first()
        self.assertEqual(tp.handicap, 0.0)
        tp.handicap = 123.0
        tp.save()
        response = self.client.get(reverse('tournament_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertContains(response, 'Handicap')
        self.assertContains(response, '123.0')
        # Clean up
        self.t4.handicaps = False
        self.t4.save()
        tp.handicap = 0.0
        tp.save()

    def test_scores_refresh(self):
        response = self.client.get(reverse('tournament_scores_refresh',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')

    def test_scores_refresh_after_finish(self):
        t = Tournament.objects.get(pk=self.t1.pk)
        self.assertIs(False, t.is_finished)
        t.is_finished = True
        t.save()
        response = self.client.get(reverse('tournament_scores_refresh',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        # Cleanup
        t.is_finished = False
        t.save()

    def test_team_scores(self):
        """No refresh, team tournament, showing current scores"""
        self.t4.team_size = 2
        self.t4.save()
        self.r41.is_team_round = True
        self.r41.is_finished = False
        self.r41.save()
        for g in self.r41.game_set.all():
            self.assertIs(True, g.is_finished)
            g.is_finished = False
            g.save()
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 calculated_rank=2,
                                 rank_override=1,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('team_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Team')
        self.assertContains(response, 'Total')
        self.assertContains(response, TEAM_NAME)
        self.assertContains(response, '123.40')
        self.assertEqual(response.context['scores'][0]['rank'], 1)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        # Clean up
        tm.delete()
        for g in self.r41.game_set.all():
            g.is_finished = True
            g.save()
        self.r41.is_finished = True
        self.r41.is_team_round = False
        self.r41.save()
        self.t4.team_size = None
        self.t4.save()

    def test_team_scores_old(self):
        """Refresh, team tournament, showing scores after last finished round"""
        t = self.t4
        self.assertIs(True, t.is_finished)
        t.team_size = 2
        t.scoring_visibility = ScoringVisibility.LAST_ROUND
        t.save()
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('team_scores_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Team')
        self.assertContains(response, 'Total')
        self.assertContains(response, TEAM_NAME)
        self.assertContains(response, '123.40')
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        # Clean up
        tm.delete()
        t.team_size = None
        t.scoring_visibility = ScoringVisibility.CURRENT
        t.save()

    def test_team_scores_refresh(self):
        """Refresh, team tournament, after Tournament completion"""
        t = self.t4
        self.assertIs(True, t.is_finished)
        self.t4.team_size = 2
        self.t4.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t4.is_finished = False
        self.t4.save()
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('team_scores_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Team')
        self.assertContains(response, 'Total')
        self.assertContains(response, TEAM_NAME)
        self.assertContains(response, '123.40')
        self.assertContains(response, '<meta http-equiv="refresh"')
        # Clean up
        tm.delete()
        self.t4.is_finished = True
        self.t4.team_size = None
        self.t4.scoring_visibility = ScoringVisibility.CURRENT
        self.t4.save()

    def test_team_scores_refresh_first_team_round(self):
        """Refresh, currently playing the first team round, non-current scores"""
        self.t4.team_size = 2
        self.t4.is_finished = False
        self.t4.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t4.save()
        self.r41.is_team_round = True
        self.r41.is_finished = False
        self.r41.save()
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('tournament_overview_4',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Team')
        self.assertContains(response, 'Total')
        self.assertContains(response, TEAM_NAME)
        self.assertNotContains(response, '123.40')
        self.assertContains(response, '<meta http-equiv="refresh"')
        # Clean up
        tm.delete()
        self.r41.is_finished = True
        self.r41.is_team_round = False
        self.r41.save()
        self.t4.team_size = None
        self.t4.scoring_visibility = ScoringVisibility.CURRENT
        self.t4.is_finished = True
        self.t4.save()

    def test_team_score_no_teams(self):
        """No refresh, non-team tournament should return 404"""
        self.assertIsNone(self.t4.team_size)
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('team_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_team_score_refresh(self):
        """Refresh to a different page, after team round, should not skip quickly"""
        self.t4.team_size = 2
        self.t4.save()
        self.r41.is_team_round = True
        self.r41.save()
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('tournament_overview_4',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Team')
        self.assertContains(response, 'Total')
        self.assertContains(response, TEAM_NAME)
        self.assertContains(response, '123.40')
        self.assertContains(response, '<meta http-equiv="refresh"')
        # Clean up
        tm.delete()
        self.r41.is_team_round = False
        self.r41.save()
        self.t4.team_size = None
        self.t4.save()

    def test_team_score_refresh_early(self):
        """Refresh to a different page, prior to team round, should skip quickly"""
        self.t4.team_size = 2
        self.t4.save()
        # Add a second round that is a team round
        r42 = Round.objects.create(tournament=self.t4,
                                   start=dt.datetime.combine(self.t4.start_date,
                                                             dt.time(hour=8,
                                                                     tzinfo=dt.timezone.utc)),
                                   scoring_system=G_SCORING_SYSTEMS[0].name,
                                   is_team_round=True,
                                   dias=False)
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('tournament_overview_4',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        # Clean up
        tm.delete()
        r42.delete()
        self.t4.team_size = None
        self.t4.save()

    def test_team_score_refresh_no_team_round(self):
        """Refresh to a different page, team-free tournament, should redirect"""
        self.assertIsNone(self.t4.team_size)
        TEAM_NAME = 'Spam, eggs, and spam'
        tm = Team.objects.create(tournament=self.t4,
                                 score=123.4,
                                 name=TEAM_NAME)
        tm.players.add(self.p1)
        response = self.client.get(reverse('tournament_overview_4',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        # Clean up
        tm.delete()
        self.t4.team_size = None
        self.t4.save()

    def test_score_graph(self):
        response = self.client.get(reverse('tournament_score_graph',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/score_graph.html')

    def test_score_graph_refresh(self):
        self.assertIs(True, self.t4.is_finished)
        self.t4.is_finished = False
        self.t4.save()
        response = self.client.get(reverse('tournament_score_graph_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/score_graph.html')
        self.assertContains(response, '<meta http-equiv="refresh"')
        # Cleanup
        self.t4.is_finished = True
        self.t4.save()

    def test_score_graph_refresh_after_end(self):
        self.assertIs(True, self.t4.is_finished)
        response = self.client.get(reverse('tournament_score_graph_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/score_graph.html')
        self.assertNotContains(response, '<meta http-equiv="refresh"')

    def test_graph(self):
        """Just the graph itself"""
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore',
                                    message=r'Attempting to set identical low and high [xy]lims makes transformation singular; automatically expanding',
                        category=UserWarning)
            response = self.client.get(reverse('graph_img_score',
                               args=(self.t4.pk,)),
                           secure=True)
        self.assertEqual(response.status_code, 200)
        # Should be a PNG image
        self.assertEqual(b'\x89PNG\r\n\x1a\n', response.content[:8])

    def test_graph_skips_hidden_round_and_uses_leader_score(self):
        rounds = list(self.t4.round_set.all())
        hidden_round = rounds[0]
        visible_round = Round.objects.create(tournament=self.t4,
                                             scoring_system=hidden_round.scoring_system,
                                             dias=hidden_round.dias,
                                             start=hidden_round.start + dt.timedelta(hours=24))
        rounds.append(visible_round)
        player = self.t4.tournamentplayer_set.first().player
        with patch.object(Round, 'show_scores', autospec=True,
                          side_effect=lambda round_obj: round_obj.pk != hidden_round.pk), \
             patch.object(Tournament, 'ranks_and_scores',
                          return_value={player: (1, 42.0)}) as mock_scores:
            response = self.client.get(reverse('graph_img_score',
                                               args=(self.t4.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_scores.call_count, len(rounds) - 1)
        self.assertEqual(b'\x89PNG\r\n\x1a\n', response.content[:8])
        visible_round.delete()

    def test_game_results(self):
        response = self.client.get(reverse('tournament_game_results',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/game_results.html')

    def test_game_results_ongoing(self):
        # Ongoing tournament
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('tournament_game_results',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/game_results.html')

    def test_game_results_refresh_after_finish(self):
        t = self.t4
        self.assertIs(True, t.is_finished)
        response = self.client.get(reverse('tournament_game_results_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/game_results.html')
        self.assertNotContains(response, '<meta http-equiv="refresh"')

    def test_game_results_refresh(self):
        t = self.t4
        self.assertIs(True, t.is_finished)
        t.is_finished = False
        t.save()
        response = self.client.get(reverse('tournament_game_results_refresh',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/game_results.html')
        self.assertContains(response, '<meta http-equiv="refresh"')
        # Cleanup
        t.is_finished = True
        t.save()

    def test_best_countries(self):
        response = self.client.get(reverse('tournament_best_countries',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/best_countries.html')

    def test_best_countries_old(self):
        self.assertEqual(ScoringVisibility.CURRENT, self.t4.scoring_visibility)
        self.t4.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t4.save()
        response = self.client.get(reverse('tournament_best_countries',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/best_countries.html')
        # Cleanup
        self.t4.scoring_visibility = ScoringVisibility.CURRENT
        self.t4.save()

    def test_best_countries_old2(self):
        self.assertEqual(ScoringVisibility.CURRENT, self.t1.scoring_visibility)
        self.t1.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t1.save()
        response = self.client.get(reverse('tournament_best_countries',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/best_countries.html')
        # Cleanup
        self.t1.scoring_visibility = ScoringVisibility.CURRENT
        self.t1.save()

    def test_best_countries_refresh(self):
        response = self.client.get(reverse('tournament_best_countries_refresh',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')

    def test_best_countries_refresh_after_finish(self):
        t = self.t1
        self.assertIs(False, t.is_finished)
        t.is_finished = True
        t.save()
        response = self.client.get(reverse('tournament_best_countries_refresh',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        # Cleanup
        t.is_finished = False
        t.save()

    def test_best_countries_with_awards(self):
        self.assertFalse(self.t4.tournamentaward_set.filter(award=self.a3).exists())
        self.assertEqual(self.t4.tournamentaward_set.count(), 0)
        TournamentAward.objects.create(tournament=self.t4, award=self.a3)
        tournament_award = TournamentAward.objects.get(tournament=self.t4, award=self.a3)
        gps = []
        for r in self.t4.round_set.all():
            for g in r.game_set.all():
                for gp in g.gameplayer_set.filter(power=self.a3.power):
                    gps.append(gp)
        gps.sort(key=lambda gp: gp.score)
        # Add the best country award to the player with the lowest score
        AwardRecipient.objects.create(tournament_award=tournament_award,
                                     tournament_player=gps[0].tournamentplayer())
        response = self.client.get(reverse('tournament_best_countries',
                                           args=(self.t4.pk,)),
                                   secure=True)
        # Verify that the player with the award gets listed at the top
        rows = response.context['rows']
        found = False
        for row in rows:
            for gameplayers in row:
                for gp in gameplayers:
                    if gp.power == self.a3.power:
                        if not found:
                            # This is the first listed player for the power of interest
                            self.assertEqual(gp, gps[0])
                            found = True
        # Cleanup
        AwardRecipient.objects.filter(tournament_award=tournament_award,
                                     tournament_player=gps[0].tournamentplayer()).delete()
        self.t4.tournamentaward_set.all().delete()

    def test_best_countries_in_progress_uses_italics_for_non_final_values(self):
        """In-progress games show tentative score and centre count in italics"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)

        gp = GamePlayer.objects.filter(game__the_round=self.r21).first()
        old_score = gp.score
        gp.score = 5.55
        gp.save(update_fields=['score'])

        response = self.client.get(reverse('tournament_best_countries',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/best_countries.html')
        self.assertContains(response, '5.55')
        self.assertGreaterEqual(response.content.decode().count('<i>'), 2)

        # Cleanup
        gp.score = old_score
        gp.save(update_fields=['score'])

    def test_enter_scores_not_logged_in(self):
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_enter_scores_regular_user(self):
        """A regular user can't enter scores for any old tournament"""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_enter_scores_manager_wrong_tournament(self):
        """A manager can't enter scores for a tournament that isn't theirs"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t3.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_scores_archived(self):
        """Nobody can enter scores for an archived tournament"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_scores_superuser(self):
        """A superuser can enter scores for any tournament"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_scores.html')

    def test_enter_scores_manager(self):
        """A manager can enter scores for their tournament"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_scores',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_scores.html')

    def test_enter_player_ranks_post(self):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        players = list(self.t2.tournamentplayer_set.order_by('calculated_rank', 'player'))
        response = self.client.get(reverse('enter_player_ranks', args=(self.t2.pk,)),
                                   secure=True)
        self.assertTemplateUsed(response, 'tournaments/enter_ranks.html')
        self.assertContains(response, str(players[0].player))
        self.assertContains(response, 'Calculated rank')
        players[0].rank_override = 2
        players[0].save(update_fields=['rank_override'])
        data = {'form-TOTAL_FORMS': str(len(players)),
                'form-INITIAL_FORMS': str(len(players)),
                'form-MAX_NUM_FORMS': '1000'}
        for index, tournament_player in enumerate(players):
            data[f'form-{index}-id'] = str(tournament_player.pk)
            if index in (0, 1):
                data[f'form-{index}-rank_override'] = '1'
            elif index == 2:
                data[f'form-{index}-rank_override'] = '4'
            else:
                data[f'form-{index}-rank_override'] = ''
        response = self.client.post(reverse('enter_player_ranks', args=(self.t2.pk,)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_scores', args=(self.t2.pk,)))
        players[0].refresh_from_db()
        players[1].refresh_from_db()
        players[2].refresh_from_db()
        self.assertEqual(players[0].rank_override, 1)
        self.assertEqual(players[1].rank_override, 1)
        self.assertEqual(players[2].rank_override, 4)
        players[0].rank_override = None
        players[0].save(update_fields=['rank_override'])

    def test_enter_team_ranks_post(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        self.t1.team_size = 2
        self.t1.save(update_fields=['team_size'])
        team1 = Team.objects.create(tournament=self.t1, name='Team One', calculated_rank=1)
        team2 = Team.objects.create(tournament=self.t1, name='Team Two', calculated_rank=2,
                                    rank_override=3)
        response = self.client.get(reverse('enter_team_ranks', args=(self.t1.pk,)),
                       secure=True)
        self.assertTemplateUsed(response, 'tournaments/enter_ranks.html')
        self.assertContains(response, team1.name)
        self.assertContains(response, 'Calculated rank')
        teams = list(self.t1.team_set.order_by('calculated_rank', 'name'))
        data = {'form-TOTAL_FORMS': str(len(teams)),
                'form-INITIAL_FORMS': str(len(teams)),
                'form-MAX_NUM_FORMS': '1000'}
        for index, team in enumerate(teams):
            data[f'form-{index}-id'] = str(team.pk)
            data[f'form-{index}-rank_override'] = '1' if team == team1 else ''
        response = self.client.post(reverse('enter_team_ranks', args=(self.t1.pk,)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('team_scores', args=(self.t1.pk,)))
        team1.refresh_from_db()
        team2.refresh_from_db()
        self.assertEqual(team1.rank_override, 1)
        self.assertIsNone(team2.rank_override)
        team1.delete()
        team2.delete()
        self.t1.team_size = None
        self.t1.save(update_fields=['team_size'])

    def test_enter_team_ranks_without_teams(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        self.assertIsNone(self.t1.team_size)
        response = self.client.get(reverse('enter_team_ranks', args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_team_ranks_no_teams_yet(self):
        """A team tournament with no teams should say so"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        self.assertFalse(self.t1.team_set.exists())
        self.t1.team_size = 2
        self.t1.save(update_fields=['team_size'])
        response = self.client.get(reverse('enter_team_ranks', args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<p>There are no teams in this tournament.</p>', html=True)
        self.assertNotContains(response, '<input type="submit"')
        self.t1.team_size = None
        self.t1.save(update_fields=['team_size'])

    def test_enter_player_ranks_not_logged_in(self):
        response = self.client.get(reverse('enter_player_ranks', args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_enter_scores_post(self):
        """A manager can enter scores for their tournament"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        old_tp_scores = {}
        old_tp_calculated_scores = {}
        old_tp_ranks = {}
        old_rp_scores = {}
        data = {'form-MAX_NUM_FORMS': '1000'}
        for i, tp in enumerate(self.t2.tournamentplayer_set.all()):
            old_tp_scores[tp] = tp.score
            old_tp_calculated_scores[tp] = tp.calculated_score
            old_tp_ranks[tp] = tp.calculated_rank
            rp = self.t2.round_numbered(1).roundplayer_set.get(player=tp.player)
            old_rp_scores[rp] = rp.score
            data[f'form-{i}-tp'] = str(tp.pk)
            data[f'form-{i}-game_scores_1'] = '0.0'
            if i == 0:
                # Give a unique value to the first TournamentPlayer
                data[f'form-{i}-round_1'] = '73.5'
                data[f'form-{i}-overall_score'] = '142.8'
            elif i == 1:
                # And don't change the second
                unchanged_rp = rp
                data[f'form-{i}-round_1'] = str(rp.score)
                unchanged_tp = tp
                data[f'form-{i}-overall_score'] = str(tp.score)
            else:
                data[f'form-{i}-round_1'] = '37.5'
                data[f'form-{i}-overall_score'] = '124.8'
        i += 1
        first_tp = next(iter(old_tp_scores))
        data['form-TOTAL_FORMS'] = f'{i}'
        data['form-INITIAL_FORMS'] = f'{i}'
        data = urlencode(data)
        response = self.client.post(reverse('enter_scores', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the scores page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_scores', args=(self.t2.pk,)))
        # And the scores entered should be saved
        for i, tp in enumerate(self.t2.tournamentplayer_set.all()):
            tp.refresh_from_db()
            rp = self.t2.round_numbered(1).roundplayer_set.get(player=tp.player)
            rp.refresh_from_db()
            if i == 0:
                self.assertEqual(rp.score, 73.5)
                self.assertEqual(tp.score, 142.8)
                self.assertEqual(tp.calculated_rank, 1)
            elif i == 1:
                self.assertEqual(rp.score, old_rp_scores[unchanged_rp])
                self.assertEqual(tp.score, old_tp_scores[unchanged_tp])
            else:
                self.assertEqual(rp.score, 37.5)
                self.assertEqual(tp.score, 124.8)
                self.assertGreaterEqual(tp.calculated_rank, 2)
        first_tp.refresh_from_db()
        self.assertEqual(first_tp.calculated_rank, 1)
        score_messages = [json.loads(entry.change_message)
                  for entry in LogEntry.objects.filter(user=self.u3)]
        self.assertTrue(any({'form': {'name': 'PlayerRoundScoreForm'}} in message
                    and {'changed': {'fields': ['Score']}} in message
                    for message in score_messages))
        # Clean up
        for tp, score in old_tp_scores.items():
            tp.score = score
            tp.calculated_score = old_tp_calculated_scores[tp]
            tp.calculated_rank = old_tp_ranks[tp]
            tp.save(update_fields=['score', 'calculated_score', 'calculated_rank'])
        for rp, score in old_rp_scores.items():
            rp.score = score
            rp.save(update_fields=['score'])

    def test_enter_handicaps_not_logged_in(self):
        self.assertIs(False, self.t1.handicaps)
        self.t1.handicaps = True
        self.t1.save()
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)
        # Cleanup
        self.t1.handicaps = False
        self.t1.save()

    def test_enter_handicaps_regular_user(self):
        """A regular user can't enter handicaps for any old tournament"""
        self.assertIs(False, self.t1.handicaps)
        self.t1.handicaps = True
        self.t1.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)
        # Cleanup
        self.t1.handicaps = False
        self.t1.save()

    def test_enter_handicaps_manager_wrong_tournament(self):
        """A manager can't enter handicaps for a tournament that isn't theirs"""
        self.assertIs(False, self.t3.handicaps)
        self.t3.handicaps = True
        self.t3.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t3.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Cleanup
        self.t3.handicaps = False
        self.t3.save()

    def test_enter_handicaps_archived(self):
        """Nobody can enter handicaps for an archived tournament"""
        self.assertIs(False, self.t4.handicaps)
        self.t4.handicaps = True
        self.t4.save()
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Cleanup
        self.t4.handicaps = False
        self.t4.save()

    def test_enter_handicaps_superuser(self):
        """A superuser can enter handicaps for any tournament"""
        self.assertIs(False, self.t1.handicaps)
        self.t1.handicaps = True
        self.t1.save()
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_handicaps.html')
        # Cleanup
        self.t1.handicaps = False
        self.t1.save()

    def test_enter_handicaps_manager(self):
        """A manager can enter handicaps for their tournament"""
        self.assertIs(False, self.t2.handicaps)
        self.t2.handicaps = True
        self.t2.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_handicaps.html')
        player_count = self.t2.tournamentplayer_set.count()
        self.assertContains(response, '<th scope="row">', count=player_count)
        self.assertContains(response, '<td>', count=player_count)
        self.assertContains(response, '<th scope="col">Player</th>', count=1)
        self.assertContains(response, '<th scope="col">Handicap</th>', count=1)
        # Cleanup
        self.t2.handicaps = False
        self.t2.save()

    def test_enter_handicaps_not_applicable(self):
        """Nobody can enter handicaps if the tournament doesn't use them"""
        self.assertIs(False, self.t2.handicaps)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_handicaps',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_handicaps_post(self):
        """A manager can enter handicaps for their tournament"""
        tps = list(self.t2.tournamentplayer_set.order_by('player'))
        for tp in tps:
            self.assertEqual(tp.handicap, 0.0)
        self.assertIs(False, self.t2.handicaps)
        self.t2.handicaps = True
        self.t2.save()
        self.t2.is_finished = True
        self.t2.save(update_fields=['is_finished'])
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        data = {'form-MAX_NUM_FORMS': '1000'}
        expected = {}
        old_scores = {}
        for i, tp in enumerate(tps):
            tp.refresh_from_db()
            old_scores[tp.id] = tp.score
            # Distinct values make index-to-player mismatches obvious.
            data[f'form-{i}-id'] = str(tp.id)
            if i == 1:
                expected[tp.id] = 0.0
                data[f'form-{i}-handicap'] = '0.0'
            else:
                value = round(100.0 + (i * 0.5), 1)
                expected[tp.id] = value
                data[f'form-{i}-handicap'] = f'{value:.1f}'
        i += 1
        data['form-TOTAL_FORMS'] = f'{i}'
        data['form-INITIAL_FORMS'] = f'{i}'
        data = urlencode(data)
        response = self.client.post(reverse('enter_handicaps', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the tournament player index page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_players', args=(self.t2.pk,)))
        # And each specific TournamentPlayer should have the intended value.
        for tp in tps:
            tp.refresh_from_db()
            self.assertAlmostEqual(tp.handicap, expected[tp.id])
            self.assertAlmostEqual(tp.score, old_scores[tp.id] + expected[tp.id])
            self.assertEqual(tp.calculated_score, tp.score)
        # Clean up
        for tp in tps:
            tp.handicap = 0.0
            tp.save(update_fields=['handicap'])
        self.t2.is_finished = False
        self.t2.save(update_fields=['is_finished'])
        self.t2.handicaps = False
        self.t2.save()

    def test_enter_handicaps_form_errors_rendered(self):
        """Invalid handicap values should be shown as field errors."""
        self.t2.handicaps = True
        self.t2.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        players = list(self.t2.tournamentplayer_set.all())
        data = {'form-MAX_NUM_FORMS': '1000'}
        for i, tp in enumerate(players):
            if i == 0:
                data[f'form-{i}-handicap'] = 'not-a-number'
            else:
                data[f'form-{i}-handicap'] = str(tp.handicap)
        data['form-TOTAL_FORMS'] = str(len(players))
        data['form-INITIAL_FORMS'] = str(len(players))
        data = urlencode(data)
        response = self.client.post(reverse('enter_handicaps', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_handicaps.html')
        self.assertContains(response, 'Enter a number.')
        self.t2.handicaps = False
        self.t2.save()

    def test_teams(self):
        self.t1.team_size = 3
        self.t1.save()
        tm = Team.objects.create(name="The test team",
                                 tournament=self.t1)
        tm.players.add(self.p1)
        response = self.client.get(reverse('teams',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/teams.html')
        # Cleanup
        tm.delete()
        self.t1.team_size = None
        self.t1.save()

    def test_teams_invalid(self):
        """Teams view should give 404 if there's no team round"""
        response = self.client.get(reverse('teams',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_teams_not_logged_in(self):
        self.assertIsNone(self.t1.team_size)
        self.t1.team_size = 3
        self.t1.save()
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)
        # Cleanup
        self.t1.team_size = None
        self.t1.save()

    def test_enter_teams_regular_user(self):
        """A regular user can't enter teams for any old tournament"""
        self.assertIsNone(self.t1.team_size)
        self.t1.team_size = 3
        self.t1.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)
        # Cleanup
        self.t1.team_size = None
        self.t1.save()

    def test_enter_teams_manager_wrong_tournament(self):
        """A manager can't enter teams for a tournament that isn't theirs"""
        self.assertIsNone(self.t3.team_size)
        self.t3.team_size = 3
        self.t3.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t3.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Cleanup
        self.t3.team_size = None
        self.t3.save()

    def test_enter_teams_archived(self):
        """Nobody can enter teams for an archived tournament"""
        self.assertIsNone(self.t4.team_size)
        self.t4.team_size = 3
        self.t4.save()
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Cleanup
        self.t4.team_size = None
        self.t4.save()

    def test_enter_teams_superuser(self):
        """A superuser can enter teams for any tournament"""
        self.assertIsNone(self.t1.team_size)
        self.t1.team_size = 3
        self.t1.save()
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_teams.html')
        # Cleanup
        self.t1.team_size = None
        self.t1.save()

    def test_enter_teams_manager(self):
        """A manager can enter teams for their tournament"""
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_teams.html')
        # Cleanup
        self.t2.team_size = None
        self.t2.save()

    def test_enter_teams_not_applicable(self):
        """Nobody can enter teams if the tournament doesn't use them"""
        self.assertIsNone(self.t2.team_size)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_teams',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_enter_teams_rejects_unranked_player(self):
        self.assertEqual(0, self.t2.team_set.count())
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        self.tp29.unranked = True
        self.tp29.save(update_fields=['unranked'])
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': 'Team 0',
                'form-0-player_0': str(self.tp29.player.pk),
                'form-0-player_1': str(self.p1.pk),
                'form-0-player_2': str(self.p3.pk),
               }
        data = urlencode(data)
        response = self.client.post(reverse('enter_teams', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_teams.html')
        self.assertContains(response, 'Select a valid choice. That choice is not one of the available choices.')
        self.assertEqual(0, self.t2.team_set.count())
        # Cleanup
        self.tp29.unranked = False
        self.tp29.save(update_fields=['unranked'])
        self.t2.team_size = None
        self.t2.save()

    def test_enter_teams_duplicate_team_names(self):
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        players = list(self.t2.tournamentplayer_set.order_by('pk'))
        tm1 = Team.objects.create(tournament=self.t2,
                      name='Existing Team 1')
        tm1.players.add(players[0].player)
        tm1.players.add(players[1].player)
        tm1.players.add(players[2].player)
        tm2 = Team.objects.create(tournament=self.t2,
                      name='Existing Team 2')
        tm2.players.add(players[3].player)
        tm2.players.add(players[4].player)
        tm2.players.add(players[5].player)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        # Submit two existing teams but change team #2 to duplicate team #1's name.
        # Formset validation should catch duplicate names before model save.
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '2',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-id': str(tm1.pk),
                'form-0-name': tm1.name,
                'form-0-player_0': str(players[0].player.pk),
                'form-0-player_1': str(players[1].player.pk),
                'form-0-player_2': str(players[2].player.pk),
                'form-1-id': str(tm2.pk),
                'form-1-name': tm1.name,
                'form-1-player_0': str(players[3].player.pk),
                'form-1-player_1': str(players[4].player.pk),
                'form-1-player_2': str(players[5].player.pk),
               }
        response = self.client.post(reverse('enter_teams', args=(self.t2.pk,)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_teams.html')
        self.assertContains(response, 'appears more than once')
        tm2.refresh_from_db()
        self.assertEqual(tm2.name, 'Existing Team 2')
        self.assertEqual(self.t2.team_set.count(), 2)
        # Cleanup
        self.t2.team_set.all().delete()
        self.t2.team_size = None
        self.t2.save()

    def test_enter_teams_model_player_error_targets_specific_field(self):
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        players = list(self.t2.tournamentplayer_set.order_by('pk'))
        tm1 = Team.objects.create(tournament=self.t2,
                      name='Existing Team 1')
        tm1.players.add(players[0].player)
        tm1.players.add(players[1].player)
        tm1.players.add(players[2].player)
        tm2 = Team.objects.create(tournament=self.t2,
                      name='Existing Team 2')
        tm2.players.add(players[3].player)
        tm2.players.add(players[4].player)
        tm2.players.add(players[5].player)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        # Submit only one form (tm1) and steal one player from tm2.
        # Formset-level duplicate checks cannot see unsubmitted teams,
        # so Team.clean() should add an error to the specific player field.
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-id': str(tm1.pk),
                'form-0-name': tm1.name,
                'form-0-player_0': str(players[0].player.pk),
                'form-0-player_1': str(players[1].player.pk),
                'form-0-player_2': str(players[3].player.pk),
               }
        response = self.client.post(reverse('enter_teams', args=(self.t2.pk,)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_teams.html')
        form = response.context['formset'].forms[0]
        self.assertFormError(form, 'player_2',
                             f'{players[3].player} appears in multiple teams')
        tm1.refresh_from_db()
        self.assertNotIn(players[3].player, tm1.players.all())
        # Cleanup
        self.t2.team_set.all().delete()
        self.t2.team_size = None
        self.t2.save()

    def test_enter_teams_create(self):
        """A manager can enter teams for their tournament"""
        self.assertEqual(0, self.t2.team_set.count())
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        data = {'form-MAX_NUM_FORMS': '1000'}
        # Create a number of teams
        tps = list(self.t2.tournamentplayer_set.all())
        teams = []
        while len(tps) > 3:
            members = []
            members.append(tps.pop().player)
            members.append(tps.pop().player)
            members.append(tps.pop().player)
            teams.append(members.copy())
        for i in range(len(teams)):
            data[f'form-{i}-name'] = f'Team {i}'
            for n, p in enumerate(teams[i]):
                data[f'form-{i}-player_{n}'] = str(p.pk)
        i += 1
        data['form-TOTAL_FORMS'] = f'{i}'
        data['form-INITIAL_FORMS'] = '0'
        data = urlencode(data)
        response = self.client.post(reverse('enter_teams', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the tournament teams page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('teams', args=(self.t2.pk,)))
        # And the teams entered should be created
        team_set = list(self.t2.team_set.all())
        self.assertEqual(len(teams), len(team_set))
        for tm in team_set:
            self.assertEqual(tm.players.count(), 3)
        # Clean up
        self.t2.team_set.all().delete()
        self.t2.team_size = None
        self.t2.save()

    def test_enter_teams_change(self):
        """A manager can modify teams for their tournament"""
        self.assertIsNone(self.t2.team_size)
        self.t2.team_size = 3
        self.t2.save()
        self.assertEqual(0, self.t2.team_set.count())
        # Create two teams
        tps = list(self.t2.tournamentplayer_set.all())
        tm1 = Team.objects.create(tournament=self.t2,
                                 name='Existing Team 1')
        tm1.players.add(tps.pop().player)
        tm1.players.add(tps.pop().player)
        tm1.players.add(tps.pop().player)
        tm2 = Team.objects.create(tournament=self.t2,
                                 name='Existing Team 2')
        tm2.players.add(tps.pop().player)
        tm2.players.add(tps.pop().player)
        tm2.players.add(tps.pop().player)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        data = {'form-MAX_NUM_FORMS': '1000'}
        # Leave one team unchanged, modify another, and create a new one
        i = 0
        data[f'form-{i}-id'] = str(tm1.pk)
        data[f'form-{i}-name'] = tm1.name
        for n, p in enumerate(tm1.players.all()):
            data[f'form-{i}-player_{n}'] = str(p.pk)
        i += 1
        data[f'form-{i}-id'] = str(tm2.pk)
        data[f'form-{i}-name'] = tm2.name
        for n, p in enumerate(tm2.players.all()):
            if n == 2:
                # Swap the second player into Team #3
                data[f'form-{i+1}-player_{n}'] = str(p.pk)
                player_swapped_to_3 = p
            else:
                data[f'form-{i}-player_{n}'] = str(p.pk)
        i += 1
        data[f'form-{i}-name'] = f'Team {i}'
        members = []
        members.append(tps.pop().player)
        members.append(tps.pop().player)
        members.append(tps.pop().player)
        for n, p in enumerate(members):
            if n == 2:
                # Swap the second player into Team #3
                data[f'form-{i-1}-player_{n}'] = str(p.pk)
                player_swapped_to_2 = p
            else:
                data[f'form-{i}-player_{n}'] = str(p.pk)
        i += 1
        data['form-TOTAL_FORMS'] = f'{i}'
        data['form-INITIAL_FORMS'] = '2'
        data = urlencode(data)
        response = self.client.post(reverse('enter_teams', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the tournament teams page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('teams', args=(self.t2.pk,)))
        # And the teams should be modified/created
        team_set = list(self.t2.team_set.all())
        self.assertEqual(3, len(team_set))
        for tm in team_set:
            self.assertEqual(tm.players.count(), 3)
        self.assertIn(player_swapped_to_2, tm2.players.all())
        self.assertIn(player_swapped_to_3, team_set[2].players.all())
        team_messages = [json.loads(entry.change_message)
                 for entry in LogEntry.objects.filter(action_flag=CHANGE)]
        self.assertTrue(any({'form': {'name': 'TeamForm'}} in message
                    and {'changed': {'fields': ['Players']}} in message
                    for message in team_messages))
        self.assertTrue(any(entry.action_flag == ADDITION
                    and {'form': {'name': 'TeamForm'}} in json.loads(entry.change_message)
                    for entry in LogEntry.objects.all()))
        # Clean up
        self.t2.team_set.all().delete()
        self.t2.team_size = None
        self.t2.save()

    def test_current_round(self):
        response = self.client.get(reverse('tournament_round',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/detail.html')

    def test_current_round_completed(self):
        """'Current round' for a tournament that has ended"""
        response = self.client.get(reverse('tournament_round',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)

    def test_current_round_none(self):
        """'Current round' for a tournament with no rounds"""
        t = Tournament.objects.create(name='no_rounds',
                                      start_date=self.t1.start_date,
                                      end_date=self.t1.end_date,
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        response = self.client.get(reverse('tournament_round', args=(t.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/no_current_round.html')
        self.assertContains(response, 'No round is currently being played.')
        self.assertContains(response, f'<a href="{t.get_absolute_url()}">Back to the tournament</a>', html=True)
        # Clean up
        t.delete()

    def test_game_image_not_logged_in(self):
        response = self.client.get(reverse('add_any_game_image',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_news(self):
        response = self.client.get(reverse('tournament_news',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/info.html')

    def test_news_ticker(self):
        response = self.client.get(reverse('tournament_news_ticker',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'tournaments/info_ticker.html')

    def test_background(self):
        response = self.client.get(reverse('tournament_background',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/info.html')

    def test_ticker(self):
        response = self.client.get(reverse('tournament_ticker',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_ticker_current_round_with_games_redirects_to_news(self):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        expected_news_url = reverse('tournament_news_ticker',
                                    args=(self.t2.pk,))

        response = self.client.get(reverse('tournament_ticker',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, expected_news_url)

    def test_ticker_current_round_with_no_games_redirects_to_background(self):
        t = Tournament.objects.create(name='ticker_no_games',
                                      start_date=self.t1.start_date,
                                      end_date=self.t1.end_date,
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        Round.objects.create(tournament=t,
                             start=dt.datetime.combine(t.start_date,
                                                       dt.time(hour=8,
                                                               tzinfo=dt.timezone.utc)),
                             scoring_system=G_SCORING_SYSTEMS[0].name,
                             dias=True)
        expected_background_url = reverse('tournament_background_ticker',
                                          args=(t.pk,))

        try:
            response = self.client.get(reverse('tournament_ticker',
                                               args=(t.pk,)),
                                       secure=True)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, expected_background_url)
        finally:
            t.delete()

    def test_ticker_no_current_round_redirects_to_background(self):
        t = Tournament.objects.create(name='ticker_no_rounds',
                                      start_date=self.t1.start_date,
                                      end_date=self.t1.end_date,
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        expected_background_url = reverse('tournament_background_ticker',
                                          args=(t.pk,))

        try:
            response = self.client.get(reverse('tournament_ticker',
                                               args=(t.pk,)),
                                       secure=True)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, expected_background_url)
        finally:
            t.delete()

    def test_language_switcher(self):
        url = reverse('tournament_detail', args=(self.t1.pk,))
        response = self.client.get(url, secure=True)
        self.assertContains(response, f'action="{reverse("set_language")}"')
        self.assertContains(response, '<option value="en" lang="en" selected>English</option>', html=True)
        self.assertContains(response, '<option value="fr" lang="fr">français</option>', html=True)
        # Choosing French should stick for subsequent pages
        response = self.client.post(reverse('set_language'),
                                    {'language': 'fr', 'next': url},
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, url)
        response = self.client.get(url, secure=True)
        self.assertContains(response, '<html lang="fr">')
        self.assertContains(response, '<option value="fr" lang="fr" selected>français</option>', html=True)

    def test_language_switcher_not_on_ticker(self):
        response = self.client.get(reverse('tournament_background_ticker', args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('set_language'))

    def test_background_ticker(self):
        response = self.client.get(reverse('tournament_background_ticker',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'tournaments/info_ticker.html')

    def test_rounds(self):
        response = self.client.get(reverse('round_index',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/index.html')

    def test_game_links(self):
        # Add an external URL to one game
        r = self.t4.round_set.first()
        for g in r.game_set.all():
            self.assertEqual(g.external_url, '')
        url = 'http://example.com/game'
        g.external_url = url
        g.save()
        response = self.client.get(reverse('tournament_game_links',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/game_links.html')
        # One game has a sandbox link, the other doesn't
        self.assertContains(response, url)
        self.assertContains(response, 'No sandbox link')
        # Clean up
        g.external_url = ''
        g.save()

    def test_enter_prefs_not_logged_in(self):
        response = self.client.get(reverse('enter_prefs',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_enter_prefs_manager(self):
        """A manager can enter preferences for players in their Tournament"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_prefs',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_prefs.html')
        player_count = self.t2.tournamentplayer_set.count()
        self.assertContains(response, '<th scope="row">', count=player_count)
        self.assertContains(response, '<td>', count=player_count)
        self.assertContains(response, '<th scope="col">Player</th>', count=1)
        self.assertContains(response, '<th scope="col">Preferences</th>', count=1)

    def test_enter_prefs_no_prefs(self):
        """Even a manager can't enter preferences for a tournament that uses another power assignment method"""
        self.assertEqual(self.t2.power_assignment, PowerAssignMethods.PREFERENCES)
        self.t2.power_assignment = PowerAssignMethods.AUTO
        self.t2.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_prefs',
                                           args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Clean up
        self.t2.power_assignment = PowerAssignMethods.PREFERENCES
        self.t2.save()

    def test_enter_prefs(self):
        """A manager can enter preferences for players in their Tournament"""
        self.assertFalse(Preference.objects.filter(player__tournament=self.t2).exists())
        # Add a Preference for two Players
        tp = self.t2.tournamentplayer_set.first()
        tp.create_preferences_from_string('ART')
        tp = self.t2.tournamentplayer_set.last()
        tp.create_preferences_from_string('FART')
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        tps = list(self.t2.tournamentplayer_set.all())
        data = {'form-MAX_NUM_FORMS': '1000'}
        expected = {}
        pref_values = ['A', 'E', 'F', 'G', 'I', 'R', 'T', 'AE', 'AT', 'RF']
        for i, tp2 in enumerate(tps):
            prefs = pref_values[i % len(pref_values)]
            expected[tp2.id] = prefs
            data[f'form-{i}-id'] = str(tp2.id)
            data[f'form-{i}-prefs'] = prefs
        i += 1
        data['form-TOTAL_FORMS'] = f'{i}'
        data['form-INITIAL_FORMS'] = f'{i}'
        data = urlencode(data)

        response = self.client.post(reverse('enter_prefs', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the tournament_detail page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_detail', args=(self.t2.pk,)))
        # ... and each specific TournamentPlayer should have the intended preferences.
        for tp in tps:
            tp.refresh_from_db()
            self.assertEqual(tp.prefs_string(), expected[tp.id])
        preference_messages = [json.loads(entry.change_message)
                               for entry in LogEntry.objects.filter(user=self.u3,
                                                                    action_flag=CHANGE)]
        self.assertTrue(any({'form': {'name': 'TournamentPlayerForm'}} in message
                            for message in preference_messages))
        # Clean up
        Preference.objects.filter(player__tournament=self.t2).all().delete()

    def test_enter_prefs_no_change(self):
        """Submitting unchanged preferences does not recreate Preference objects."""
        # Set up initial preferences for all players
        tps = list(self.t2.tournamentplayer_set.order_by('player'))
        pref_strings = ['ART', 'FART', 'GRIT']
        for i, tp in enumerate(tps):
            tp.create_preferences_from_string(pref_strings[i % len(pref_strings)])
        # Record PK of every Preference so we can detect delete/recreate
        original_pks = set(Preference.objects.filter(player__tournament=self.t2).values_list('pk', flat=True))
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        # POST the same prefs back
        data = {'form-MAX_NUM_FORMS': '1000',
                'form-TOTAL_FORMS': str(len(tps)),
                'form-INITIAL_FORMS': str(len(tps))}
        for i, tp in enumerate(tps):
            data[f'form-{i}-id'] = str(tp.id)
            data[f'form-{i}-prefs'] = pref_strings[i % len(pref_strings)]
        response = self.client.post(reverse('enter_prefs', args=(self.t2.pk,)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        # Preference PKs must be identical — save() was not called on unchanged forms
        current_pks = set(Preference.objects.filter(player__tournament=self.t2).values_list('pk', flat=True))
        self.assertEqual(original_pks, current_pks)
        # Clean up
        Preference.objects.filter(player__tournament=self.t2).delete()

    def test_enter_prefs_form_errors_rendered(self):
        """Invalid preference strings should be shown as field errors."""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        players = list(self.t2.tournamentplayer_set.all())
        data = {'form-MAX_NUM_FORMS': '1000'}
        for i, _tp in enumerate(players):
            data[f'form-{i}-id'] = str(_tp.id)
            if i == 0:
                data[f'form-{i}-prefs'] = 'X'
            else:
                data[f'form-{i}-prefs'] = 'FART'
        data['form-TOTAL_FORMS'] = str(len(players))
        data['form-INITIAL_FORMS'] = str(len(players))
        data = urlencode(data)

        response = self.client.post(reverse('enter_prefs', args=(self.t2.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/enter_prefs.html')
        self.assertContains(response, 'contains invalid character(s)')

    def test_upload_prefs_not_logged_in(self):
        response = self.client.get(reverse('upload_prefs',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_upload_prefs_head(self):
        """HEAD would be treated as an upload, so it isn't allowed"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.head(reverse('upload_prefs', args=(self.t2.pk,)),
                                    secure=True)
        self.assertEqual(response.status_code, 405)

    def test_enter_prefs_put(self):
        """Form pages only accept GET, HEAD, and POST"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.put(reverse('enter_prefs', args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'GET, HEAD, POST')

    def test_upload_prefs_logs_changes(self):
        tp = self.t2.tournamentplayer_set.first()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        csv_data = ('Id,First Name,Last Name,Preferences\n'
                    f'{tp.pk},{tp.player.first_name},{tp.player.last_name},AE\n')
        response = self.client.post(reverse('upload_prefs', args=(self.t2.pk,)),
                                    {'csv_file': SimpleUploadedFile('prefs.csv',
                                                                     csv_data.encode('utf-8'),
                                                                     content_type='text/csv')},
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any({'form': {'name': 'Preferences CSV import'}} in json.loads(entry.change_message)
                            for entry in LogEntry.objects.filter(user=self.u3)))

    def test_self_check_in_control_get(self):
        """Each round's checkbox should be a table row, labelled with the round"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('self_check_in_control', args=(self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/self_check_in_control.html')
        round_count = self.t2.round_set.count()
        self.assertGreater(round_count, 0)
        for number in range(1, round_count + 1):
            self.assertContains(response,
                                f'<th><label for="id_round_{number}">Round {number}:</label></th>',
                                count=1,
                                html=True)
        self.assertContains(response, '<tr>', count=round_count)
        self.assertNotContains(response, '<div>')

    def test_self_check_in_control_logs_changes(self):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        data = {f'round_{number}': 'on'
                for number in range(1, self.t2.round_set.count() + 1)}
        response = self.client.post(reverse('self_check_in_control', args=(self.t2.pk,)),
                                    data,
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any(
            any(message.get('changed', {}).get('fields') == ['Enable Check In', 'Check In Email Sent']
                for message in json.loads(entry.change_message))
            and {'form': {'name': 'EnableCheckInForm'}} in json.loads(entry.change_message)
            for entry in LogEntry.objects.filter(user=self.u3)))

    @patch('tournament.tournament_views.send_roll_call_emails', return_value=(1, 3))
    def test_self_check_in_control_some_emails_fail(self, mock_send):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        r = self.t2.round_numbered(1)
        self.assertFalse(r.check_in_email_sent)
        response = self.client.post(reverse('self_check_in_control', args=(self.t2.pk,)),
                                    {'round_1': 'on'},
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([str(m) for m in get_messages(response.wsgi_request)],
                         ['1 of 3 self-check-in emails failed to send.'])
        r.refresh_from_db()
        self.assertTrue(r.check_in_email_sent)

    @patch('tournament.tournament_views.send_roll_call_emails', return_value=(3, 3))
    def test_self_check_in_control_all_emails_fail(self, mock_send):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        r = self.t2.round_numbered(1)
        self.assertFalse(r.check_in_email_sent)
        response = self.client.post(reverse('self_check_in_control', args=(self.t2.pk,)),
                                    {'round_1': 'on'},
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual([str(m) for m in get_messages(response.wsgi_request)],
                         ['3 of 3 self-check-in emails failed to send.'])
        r.refresh_from_db()
        self.assertTrue(r.enable_check_in)
        # Left unset so they're retried
        self.assertFalse(r.check_in_email_sent)

    def test_prefs_csv(self):
        response = self.client.get(reverse('prefs_csv',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)

    def test_seeder_bias_not_logged_in(self):
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_seeder_bias_missing_perm(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_seeder_bias_not_manager(self):
        """User that can add SeederBias but not to this tournament"""
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_seeder_bias(self):
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t1).count(), 0)
        self.assertIs(True, self.t1.editable)
        # Add a SeederBias for t1
        tp1 = self.t1.tournamentplayer_set.first()
        tp2 = self.t1.tournamentplayer_set.last()
        SeederBias.objects.create(player1=tp1, player2=tp2)
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/seeder_bias.html')
        # Shouldn't matter if the tournament is editable
        self.t1.editable = False
        self.t1.save()
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/seeder_bias.html')
        # Clean up
        SeederBias.objects.filter(player1__tournament=self.t1).delete()
        self.t1.editable = True
        self.t1.save()

    def test_seeder_bias_suggestions(self):
        """List of suggested SeederBiases is correct"""
        # Add u1 as a manager of t1 so they can edit it but can't see t2
        self.t1.managers.add(self.u1)
        # and give them the appropriate permission
        perm = Permission.objects.get(name='Can add seeder bias')
        self.u1.user_permissions.add(perm)
        # Add a SeederBias for p1 and p3 for previous tournaments,
        # both visible (t4) and not visible (t2)
        for t in [self.t4, self.t2]:
            tp1 = t.tournamentplayer_set.get(player=self.p1)
            tp2 = t.tournamentplayer_set.get(player=self.p3)
            SeederBias.objects.create(player1=tp1, player2=tp2)
        # Log in as someone who can edit t1 and can't see t2
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # Retrieve the page for t1 (which has p1 and p3, and is editable)
        response = self.client.get(reverse('seeder_bias',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/seeder_bias.html')
        # Check that the right suggestions appear in the list
        sb = SeederBias.objects.get(player1__tournament=self.t2)
        self.assertNotContains(response, str(sb))
        sb = SeederBias.objects.get(player1__tournament=self.t4)
        self.assertContains(response, str())
        # Clean up
        for t in [self.t4, self.t2]:
            SeederBias.objects.filter(player1__tournament=t).delete()
        self.u1.user_permissions.remove(perm)
        self.t1.managers.remove(self.u1)

    def test_seeder_bias_add(self):
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t2).count(), 0)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        # Pick two suitable TournamentPlayers
        tp1 = self.t2.tournamentplayer_set.first()
        tp2 = self.t2.tournamentplayer_set.last()
        url = reverse('seeder_bias', args=(self.t2.pk,))
        data = urlencode({'player1': str(tp1.pk),
                          'player2': str(tp2.pk)})
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # it should redirect back to the same URL
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, url)
        # ... and the SeederBias should be created
        sb_qs = SeederBias.objects.filter(player1__tournament=self.t2)
        self.assertEqual(sb_qs.count(), 1)
        sb = sb_qs.get()
        self.assertEqual(sb.player1, tp1)
        self.assertEqual(sb.player2, tp2)
        # Clean up
        sb.delete()

    def test_seeder_bias_add_error(self):
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t2).count(), 0)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        # Pick two suitable TournamentPlayers
        tp1 = self.t2.tournamentplayer_set.first()
        url = reverse('seeder_bias', args=(self.t2.pk,))
        data = urlencode({'player1': str(tp1.pk),
                          'player2': str(tp1.pk)})
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # page should contain an error
        self.assertContains(response, 'players_must_differ')
        # ... and no SeederBias should be created
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t2).count(), 0)

    def test_seeder_bias_remove(self):
        # Add two SeederBias objects just for this test
        sb1 = SeederBias.objects.create(player1=self.t2.tournamentplayer_set.first(),
                                        player2=self.t2.tournamentplayer_set.last())
        sb2 = SeederBias.objects.create(player1=self.t2.tournamentplayer_set.first(),
                                        player2=self.tp29)
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t2).count(), 2)
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        url = reverse('seeder_bias', args=(self.t2.pk,))
        data = urlencode({f'delete_{sb2.pk}': 'Remove Bias'})
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # it should redirect back to the same URL
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, url)
        # ... and the SeederBias should be deleted
        self.assertEqual(SeederBias.objects.filter(player1__tournament=self.t2).count(), 1)
        self.assertFalse(SeederBias.objects.filter(pk=sb2.pk).exists())
        # Clean up
        sb1.delete()

    def test_seeder_bias_archived(self):
        """Try to add SeederBias to an archived Tournament"""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        # Pick two suitable TournamentPlayers
        tp1 = self.t4.tournamentplayer_set.first()
        tp2 = self.t4.tournamentplayer_set.last()
        url = reverse('seeder_bias', args=(self.t4.pk,))
        data = urlencode({'player1': str(tp1.pk),
                          'player2': str(tp2.pk)})
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 404)

    def test_api(self):
        # Change one of the games to not be finished
        r = self.t4.round_numbered(1)
        g = r.game_set.first()
        self.assertIs(True, g.is_finished)
        g.is_finished = False
        g.save()
        # Add an unranked TournamentPlayer who didn't play
        tp = TournamentPlayer.objects.create(player=self.p2,
                                             tournament=self.t4,
                                             unranked=True)
        response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        game_player = g.gameplayer_set.order_by('power').first()
        game_player_data = response.json()['rounds']['1']['games'][g.name]['players']
        game_player_entry = game_player_data[str(game_player.power)]
        self.assertEqual(game_player.player.pk, game_player_entry['id'])
        self.assertEqual(game_player.player.wdr_player_id,
                 game_player_entry['wdr_id'])
        # Cleanup
        g.is_finished = True
        g.save()
        tp.delete()

    def test_api_no_powers(self):
        g = self.t4.round_numbered(1).game_set.first()
        self.assertIs(True, g.is_finished)
        powers = {gp.pk: gp.power for gp in g.gameplayer_set.all()}
        g.gameplayer_set.update(power=None)
        try:
            response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                       secure=True)
        finally:
            for gp in g.gameplayer_set.all():
                gp.power = powers[gp.pk]
                gp.save(update_fields=['power'])
        self.assertEqual(response.status_code, 200)
        players = response.json()['rounds']['1']['games'][g.name]['players']
        self.assertEqual(set(players.keys()), {str(p) for p in GreatPower.objects.all()})
        for entry in players.values():
            self.assertNotIn('name', entry)
            self.assertNotIn('score', entry)
            self.assertIn('final_scs', entry)
            self.assertIn('elimination_year', entry)

    def test_api_uses_rank_override(self):
        tp = self.t4.tournamentplayer_set.select_related('player').first()
        tp.calculated_rank = 2
        tp.rank_override = 1
        tp.save(update_fields=['calculated_rank', 'rank_override'])
        response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                   secure=True)
        result = next(result for result in response.json()['results']
                      if result['player_name'] == str(tp.player))
        self.assertEqual(result['ranking'], 1)

    def test_api_includes_player_attributes(self):
        tp = self.t4.tournamentplayer_set.select_related('player').first()
        tp.backstabbr_username = 'ampersand'
        tp.location = 'Cambridge'
        tp.save(update_fields=['backstabbr_username', 'location'])
        tp.player.backstabbr_profile_url = 'https://backstabbr.com/user/ampersand'
        tp.player.nationalities = 'CA'
        tp.player.save(update_fields=['backstabbr_profile_url', 'nationalities'])

        response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                   secure=True)
        result = next(result for result in response.json()['results']
                      if result['player_id'] == tp.player.pk)
        self.assertEqual({'player_name': str(tp.player),
                          'player_id': tp.player.pk,
                          'first_name': tp.player.first_name,
                          'last_name': tp.player.last_name,
                          'nationalities': ['CA'],
                          'backstabbr_username': 'ampersand',
                          'backstabbr_profile_url': 'https://backstabbr.com/user/ampersand',
                          'player_url': 'https://testserver/players/%d/' % tp.player.pk,
                          'player_wdr_id': tp.player.wdr_player_id,
                          'player_wdr_url': tp.player.wdr_url(),
                          'location': 'Cambridge'},
                         {key: result[key] for key in (
                             'player_name', 'player_id', 'first_name', 'last_name',
                             'nationalities', 'backstabbr_username',
                             'backstabbr_profile_url', 'player_url',
                             'player_wdr_id', 'player_wdr_url', 'location')})

    def test_api2(self):
        # Change one of the games to not be finished
        r = self.t4.round_numbered(1)
        g = r.game_set.first()
        self.assertIs(True, g.is_finished)
        g.is_finished = False
        g.save()
        # Change to non-round-based scoring systems
        tss = self.t4.tournament_scoring_system
        rss = self.t4.round_scoring_system
        self.t4.tournament_scoring_system = 'Sum best 3 games in any rounds'
        self.t4.round_scoring_system = 'None'
        self.t4.save()
        # Give out a couple of awards
        a1 = Award.objects.create(name='Best Haircut')
        a2 = Award.objects.create(name='Best France', power=self.france)
        TournamentAward.objects.bulk_create([TournamentAward(tournament=self.t4, award=award)
                              for award in (a1, a2)])
        ta1 = TournamentAward.objects.get(tournament=self.t4, award=a1)
        ta2 = TournamentAward.objects.get(tournament=self.t4, award=a2)
        AwardRecipient.objects.create(tournament_award=ta1,
                                      tournament_player=self.t4.tournamentplayer_set.first())
        AwardRecipient.objects.create(tournament_award=ta2,
                                      tournament_player=self.t4.tournamentplayer_set.last())
        response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        # Cleanup
        self.t4.tournamentaward_set.all().delete()
        g.is_finished = True
        g.save()
        self.t4.tournament_scoring_system = tss
        self.t4.round_scoring_system = rss
        self.t4.save()

    def test_api_with_manager(self):
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('api_tournament', args=(1, self.t2.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        manager = next(manager for manager in response.json()['managers']
                if manager['name'] == str(self.p11))
        self.assertEqual(self.p11.pk, manager['id'])
        self.assertEqual(self.p11.wdr_player_id, manager['wdr_id'])

    def test_api_with_manager_without_player(self):
        u = User.objects.create_user(username='manager_without_player',
                                     password='MyPassword')
        self.t4.managers.add(u)
        self.client.login(username='manager_without_player', password='MyPassword')
        with patch('builtins.print') as mock_print:
            response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                       secure=True)
        # The missing player link should be reported
        self.assertEqual(mock_print.call_count, 1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        self.assertEqual(response.json()['managers'], [])
        self.t4.managers.remove(u)
        u.delete()

    def test_api_invalid_version(self):
        response = self.client.get(reverse('api_tournament', args=(7, self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    # Tournaments whose scores aren't public
    SCORE_PAGES = ['tournament_scores',
                   'tournament_scores_refresh',
                   'tournament_overview',
                   'tournament_overview_3',
                   'tournament_best_countries',
                   'tournament_best_countries_refresh',
                   'tournament_score_graph',
                   'tournament_score_graph_refresh',
                   'graph_img_score']

    def _scores_hidden(self):
        return patch.object(Tournament, 'scores_are_public', new_callable=PropertyMock, return_value=False)

    def test_score_pages_scores_hidden(self):
        with self._scores_hidden():
            for url_name in self.SCORE_PAGES:
                with self.subTest(url_name=url_name):
                    response = self.client.get(reverse(url_name, args=(self.t4.pk,)),
                                               secure=True)
                    self.assertEqual(response.status_code, 404)

    def test_score_pages_scores_hidden_manager(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        with self._scores_hidden():
            for url_name in self.SCORE_PAGES:
                with self.subTest(url_name=url_name):
                    response = self.client.get(reverse(url_name, args=(self.t4.pk,)),
                                               secure=True)
                    self.assertEqual(response.status_code, 200)

    def test_detail_scores_hidden(self):
        with self._scores_hidden():
            response = self.client.get(reverse('tournament_detail', args=(self.t4.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Tournament scoring')
        for url_name in ['tournament_scores', 'tournament_best_countries',
                         'tournament_score_graph']:
            with self.subTest(url_name=url_name):
                self.assertNotContains(response, reverse(url_name, args=(self.t4.pk,)))
        self.assertContains(response, reverse('tournament_game_results', args=(self.t4.pk,)))

    def test_detail_unfinished_scores_hidden(self):
        self.assertIs(False, self.t1.is_finished)
        with self._scores_hidden():
            response = self.client.get(reverse('tournament_detail', args=(self.t1.pk,)),
                                       secure=True)
        self.assertContains(response, reverse('framesets', args=(self.t1.pk,)))
        self.assertNotContains(response, reverse('tournament_scores', args=(self.t1.pk,)))

    def test_game_results_scores_hidden(self):
        response = self.client.get(reverse('tournament_game_results', args=(self.t4.pk,)),
                                   secure=True)
        self.assertContains(response, '(Best ')
        with self._scores_hidden():
            response = self.client.get(reverse('tournament_game_results', args=(self.t4.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '(Best ')

    def test_view_scores_hidden(self):
        with self._scores_hidden():
            response = self.client.get(reverse('tournament_views', args=(self.t4.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('tournament_overview', args=(self.t4.pk,)))
        self.assertNotContains(response, reverse('tournament_scores_refresh', args=(self.t4.pk,)))

    def test_index_scores_hidden(self):
        with self._scores_hidden():
            response = self.client.get(reverse('index'), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, reverse('tournament_scores', args=(self.t4.pk,)))

    def test_news_scores_hidden(self):
        with self._scores_hidden():
            response = self.client.get(reverse('tournament_news', args=(self.t1.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'score')

    def test_api_scores_hidden(self):
        with self._scores_hidden():
            response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertNotIn('tournament_scoring_system', data)
        self.assertNotIn('round_scoring_system', data)
        for num, r in data['rounds'].items():
            self.assertNotIn('scoring_system', r)
            for g in r['games'].values():
                for entry in g['players'].values():
                    self.assertNotIn('score', entry)
        self.assertTrue(data['results'])
        for entry in data['results']:
            for key in ['ranking', 'score', 'score_breakdown']:
                with self.subTest(player=entry['player_name'], key=key):
                    self.assertNotIn(key, entry)

    def test_api_scores_hidden_manager(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        with self._scores_hidden():
            response = self.client.get(reverse('api_tournament', args=(1, self.t4.pk,)),
                                       secure=True)
        data = response.json()
        self.assertIn('tournament_scoring_system', data)
        for entry in data['results']:
            self.assertIn('score', entry)

    def test_secret_scoring(self):
        self.t4.scoring_visibility = ScoringVisibility.SECRET
        self.t4.save(update_fields=['scoring_visibility'])
        try:
            response = self.client.get(reverse('tournament_scores', args=(self.t4.pk,)),
                                       secure=True)
            self.assertEqual(response.status_code, 404)
            response = self.client.get(reverse('tournament_detail', args=(self.t4.pk,)),
                                       secure=True)
            self.assertNotContains(response, 'Tournament scoring')
            self.client.login(username=self.USERNAME2, password=self.PWORD2)
            response = self.client.get(reverse('tournament_scores', args=(self.t4.pk,)),
                                       secure=True)
            self.assertEqual(response.status_code, 200)
            response = self.client.get(reverse('tournament_detail', args=(self.t4.pk,)),
                                       secure=True)
            self.assertContains(response, 'Tournament scoring')
        finally:
            self.t4.scoring_visibility = ScoringVisibility.CURRENT
            self.t4.save(update_fields=['scoring_visibility'])

    def test_tournament_awards(self):
        """Should be viewable without logging in"""
        response = self.client.get(reverse('tournament_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards.html')
        self.assertContains(response, self.a1.description)
        self.assertContains(response, self.a2.description)
        self.assertContains(response, self.a3.description)

    def test_tournament_awards_afterwards(self):
        """For a finished Tournament, it should show who received the awards"""
        self.assertEqual(self.t4.tournamentaward_set.count(), 0)
        for tp in self.t4.tournamentplayer_set.all():
            self.assertEqual(tp.awards.count(), 0)
        # Give some awards out
        TournamentAward.objects.bulk_create([TournamentAward(tournament=self.t4, award=award)
                              for award in (self.a1, self.a2)])
        ta1 = TournamentAward.objects.get(tournament=self.t4, award=self.a1)
        ta2 = TournamentAward.objects.get(tournament=self.t4, award=self.a2)
        AwardRecipient.objects.create(tournament_award=ta1, tournament_player=self.tp41)
        AwardRecipient.objects.create(tournament_award=ta2, tournament_player=self.tp41)
        tp = self.t4.tournamentplayer_set.get(player__first_name='Derek')
        AwardRecipient.objects.create(tournament_award=ta2, tournament_player=tp)
        response = self.client.get(reverse('tournament_awards',
                                           args=(self.t4.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards.html')
        # ta1 has a single recipient, ta2 has two, so is shared
        self.assertContains(response, self.a1.name)
        self.assertNotContains(response, f'{self.a1.name} (shared)')
        self.assertContains(response, f'{self.a2.name} (shared)')
        # Clean up
        self.t4.tournamentaward_set.all().delete()

    def test_tournament_awards_finished_with_no_players(self):
        today = dt.date.today()
        t = Tournament.objects.create(name='t-awards-empty',
                                      start_date=today,
                                      end_date=today + dt.timedelta(hours=24),
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True,
                                      is_finished=True)
        response = self.client.get(reverse('tournament_awards',
                                           args=(t.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards.html')
        self.assertContains(response, 'No awards were given')

    def _empty_tournament(self, name, **kwargs):
        today = dt.date.today()
        return Tournament.objects.create(name=name,
                                         start_date=today,
                                         end_date=today + dt.timedelta(hours=24),
                                         round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                         tournament_scoring_system='Sum all round scores',
                                         draw_secrecy=DrawSecrecy.SECRET,
                                         is_published=True,
                                         **kwargs)

    def test_empty_tournament_pages(self):
        t = self._empty_tournament('t-empty-pages')
        for url_name, text in [('tournament_awards', 'No awards'),
                               ('tournament_wdd_awards', 'No awards'),
                               ('tournament_best_countries', 'No results yet'),
                               ('tournament_scores', 'No players are registered for this tournament.'),
                               ('tournament_game_results', 'No players are registered for this tournament.')]:
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name, args=(t.pk,)),
                                           secure=True)
                self.assertContains(response, text)
                self.assertNotContains(response, '<table')
        t.delete()

    def test_best_countries_scores_hidden_no_finished_round(self):
        # Games exist, but no Round has finished, so no results can be shown
        self.assertEqual(ScoringVisibility.CURRENT, self.t4.scoring_visibility)
        self.t4.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t4.save()
        finished = list(self.t4.round_set.filter(is_finished=True))
        self.t4.round_set.update(is_finished=False)
        try:
            response = self.client.get(reverse('tournament_best_countries',
                                               args=(self.t4.pk,)),
                                       secure=True)
        finally:
            for r in finished:
                r.is_finished = True
                r.save(update_fields=['is_finished'])
            self.t4.scoring_visibility = ScoringVisibility.CURRENT
            self.t4.save()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No results yet')

    def test_enter_awards_post_not_logged_in(self):
        response = self.client.get(reverse('enter_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_enter_awards_post_missing_perms(self):
        perm = Permission.objects.get(name='Can change tournament player')
        self.u3.user_permissions.remove(perm)
        self.u3.save()
        self.client.login(username=self.USERNAME3, password=self.PWORD3)
        response = self.client.get(reverse('enter_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        # TODO This isn't right given that they are logged in...
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)
        # Cleanup
        perm = Permission.objects.get(name='Can change tournament player')
        self.u3.user_permissions.add(perm)
        self.u3.save()

    def test_enter_awards_get(self):
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards_form.html')
        # Each award has two blank rows, and row classes restart for each award
        self.assertFalse(AwardRecipient.objects.filter(tournament_award__tournament=self.t1).exists())
        award_count = self.t1.tournamentaward_set.count()
        self.assertGreater(award_count, 1)
        self.assertContains(response, '<tr class="odd_row">', count=award_count)
        self.assertContains(response, '<tr class="even_row">', count=award_count)

    def test_enter_awards_row_classes_restart(self):
        """Each award's table should start with an odd row."""
        ta = self.t1.tournamentaward_set.order_by('award__name').first()
        # Give the first award three rows, so that its table ends with an odd row
        ar = AwardRecipient.objects.create(tournament_award=ta,
                                           tournament_player=self.t1.tournamentplayer_set.first())
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        response = self.client.get(reverse('enter_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        tables = response.content.decode().split('<tbody>')[1:]
        self.assertEqual(len(tables), self.t1.tournamentaward_set.count())
        for table in tables:
            first_row = table[table.index('<tr class="'):]
            self.assertTrue(first_row.startswith('<tr class="odd_row">'))
        # Cleanup
        ar.delete()

    def test_enter_awards_post(self):
        # Give some awards to players beforehand
        tournament_awards = list(self.t1.tournamentaward_set.select_related('award').order_by('award__name'))
        power_award = next(ta for ta in tournament_awards if ta.award.power_id)
        game = Game.objects.create(name='award-test-game',
                                   the_round=self.t1.round_set.first(),
                                   started_at=self.t1.round_set.first().start,
                                   the_set=GameSet.objects.first())
        GamePlayer.objects.create(player=self.t1.tournamentplayer_set.first().player,
                                  game=game,
                                  power=power_award.award.power)
        ta_first = tournament_awards[0]
        ta_last = tournament_awards[-1]
        AwardRecipient.objects.create(tournament_award=ta_first,
                                      tournament_player=self.t1.tournamentplayer_set.last())
        AwardRecipient.objects.create(tournament_award=ta_last,
                                      tournament_player=self.t1.tournamentplayer_set.first())
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        tps = list(self.t1.tournamentplayer_set.all())
        data = {}
        expected = {}
        for i, ta in enumerate(tournament_awards):
            prefix = f'ta-{ta.pk}'
            existing = list(ta.awardrecipient_set.all())
            data[f'{prefix}-TOTAL_FORMS'] = str(len(existing) + 2)
            data[f'{prefix}-INITIAL_FORMS'] = str(len(existing))
            data[f'{prefix}-MIN_NUM_FORMS'] = '0'
            data[f'{prefix}-MAX_NUM_FORMS'] = '1000'
            tp = tps[i % len(tps)]
            # Replace any existing recipient with the chosen player, or use
            # the first blank row if there's no existing recipient.
            if existing:
                data[f'{prefix}-0-id'] = str(existing[0].pk)
            else:
                data[f'{prefix}-0-id'] = ''
            data[f'{prefix}-0-tournament_player'] = str(tp.id)
            data[f'{prefix}-0-game'] = ''
            for j in range(1, len(existing) + 2):
                data[f'{prefix}-{j}-id'] = str(existing[j].pk) if j < len(existing) else ''
                data[f'{prefix}-{j}-tournament_player'] = ''
                data[f'{prefix}-{j}-game'] = ''
            expected[ta.pk] = {tp.id}
        data = urlencode(data, doseq=True)
        response = self.client.post(reverse('enter_awards', args=(self.t1.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_awards', args=(self.t1.pk,)))
        # Check each award has exactly the player submitted for that row.
        for ta in tournament_awards:
            actual = set(ta.awardrecipient_set.values_list('tournament_player_id', flat=True))
            self.assertEqual(actual, expected[ta.pk])
        # Cleanup
        AwardRecipient.objects.filter(tournament_award__in=tournament_awards).delete()

    def test_enter_awards_form_errors_rendered(self):
        """Invalid award recipient selection should be shown as a field error."""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        tournament_awards = list(self.t1.tournamentaward_set.select_related('award').order_by('award__name'))
        data = {}
        for i, ta in enumerate(tournament_awards):
            prefix = f'ta-{ta.pk}'
            data[f'{prefix}-TOTAL_FORMS'] = '2'
            data[f'{prefix}-INITIAL_FORMS'] = '0'
            data[f'{prefix}-MIN_NUM_FORMS'] = '0'
            data[f'{prefix}-MAX_NUM_FORMS'] = '1000'
            data[f'{prefix}-0-id'] = ''
            data[f'{prefix}-0-tournament_player'] = '999999' if i == 0 else ''
            data[f'{prefix}-0-game'] = ''
            data[f'{prefix}-1-id'] = ''
            data[f'{prefix}-1-tournament_player'] = ''
            data[f'{prefix}-1-game'] = ''
        data = urlencode(data, doseq=True)
        response = self.client.post(reverse('enter_awards', args=(self.t1.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards_form.html')
        self.assertContains(response, 'Select a valid choice')

    def test_enter_awards_hidden_field_errors_rendered(self):
        """Hidden field validation errors should be visible to users."""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        tournament_awards = list(self.t1.tournamentaward_set.select_related('award').order_by('award__name'))
        ta = tournament_awards[0]
        tp = self.t1.tournamentplayer_set.first()
        existing = AwardRecipient.objects.create(tournament_award=ta, tournament_player=tp)
        data = {}
        for other_ta in tournament_awards:
            prefix = f'ta-{other_ta.pk}'
            if other_ta.pk == ta.pk:
                data[f'{prefix}-TOTAL_FORMS'] = '3'
                data[f'{prefix}-INITIAL_FORMS'] = '1'
                data[f'{prefix}-MIN_NUM_FORMS'] = '0'
                data[f'{prefix}-MAX_NUM_FORMS'] = '1000'
                # Omit the hidden id field to trigger a hidden-field validation error.
                data[f'{prefix}-0-tournament_player'] = str(tp.id)
                data[f'{prefix}-0-game'] = ''
                data[f'{prefix}-1-id'] = ''
                data[f'{prefix}-1-tournament_player'] = ''
                data[f'{prefix}-1-game'] = ''
                data[f'{prefix}-2-id'] = ''
                data[f'{prefix}-2-tournament_player'] = ''
                data[f'{prefix}-2-game'] = ''
            else:
                data[f'{prefix}-TOTAL_FORMS'] = '2'
                data[f'{prefix}-INITIAL_FORMS'] = '0'
                data[f'{prefix}-MIN_NUM_FORMS'] = '0'
                data[f'{prefix}-MAX_NUM_FORMS'] = '1000'
                data[f'{prefix}-0-id'] = ''
                data[f'{prefix}-0-tournament_player'] = ''
                data[f'{prefix}-0-game'] = ''
                data[f'{prefix}-1-id'] = ''
                data[f'{prefix}-1-tournament_player'] = ''
                data[f'{prefix}-1-game'] = ''
        data = urlencode(data, doseq=True)
        response = self.client.post(reverse('enter_awards', args=(self.t1.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards_form.html')
        self.assertContains(response,
                            '<td><ul class="errorlist nonfield"><li>(Hidden field id) This field is required.</li></ul></td>',
                            html=True)
        # Cleanup
        existing.delete()

    def test_enter_awards_row_errors_rendered(self):
        """Row-level errors should be shown in a table cell."""
        self.client.login(username=self.USERNAME2, password=self.PWORD2)
        tournament_awards = list(self.t1.tournamentaward_set.select_related('award').order_by('award__name'))
        ta = next(ta for ta in tournament_awards if ta.award.power_id is None)
        tp = self.t1.tournamentplayer_set.filter(unranked=False).first()
        data = {}
        for other_ta in tournament_awards:
            prefix = f'ta-{other_ta.pk}'
            data[f'{prefix}-TOTAL_FORMS'] = '2'
            data[f'{prefix}-INITIAL_FORMS'] = '0'
            data[f'{prefix}-MIN_NUM_FORMS'] = '0'
            data[f'{prefix}-MAX_NUM_FORMS'] = '1000'
            for i in range(2):
                data[f'{prefix}-{i}-id'] = ''
                # The same player twice for one award
                data[f'{prefix}-{i}-tournament_player'] = str(tp.id) if other_ta == ta else ''
                data[f'{prefix}-{i}-game'] = ''
        data = urlencode(data, doseq=True)
        response = self.client.post(reverse('enter_awards', args=(self.t1.pk,)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards_form.html')
        self.assertContains(response,
                            '<td><ul class="errorlist"><li>Please correct the duplicate values below.',
                            count=1)
        self.assertFalse(AwardRecipient.objects.filter(tournament_award=ta).exists())

    def test_tournament_wdd_awards(self):
        """Should be viewable without logging in"""
        response = self.client.get(reverse('tournament_wdd_awards',
                                           args=(self.t1.pk,)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'tournaments/awards.html')
        # WDD awards view uses numbered_list=True, so only non-power awards should be listed.
        self.assertContains(response, '<ol>', html=False)
        self.assertContains(response, str(self.a1))
        self.assertContains(response, str(self.a2))
        self.assertNotContains(response, str(self.a3))
