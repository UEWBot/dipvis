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

import datetime as dt
import json
from urllib.parse import urlencode
from unittest.mock import patch

from django.contrib.admin.models import ADDITION, CHANGE, DELETION, LogEntry
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, tag
from django.urls import reverse

from tournament.diplomacy import GameSet, GreatPower, SupplyCentre
from tournament.game_scoring import G_SCORING_SYSTEMS
from tournament.game_views import _graph_end_year
from tournament import backstabbr
from tournament import webdip
from tournament.models import (R_SCORING_SYSTEMS, T_SCORING_SYSTEMS,
                               CentreCount, DrawProposal, DrawSecrecy, Game,
                               GamePlayer, Round, RoundPlayer, Seasons,
                               SupplyCentreOwnership, Tournament,
                               TournamentPlayer)
from tournament.players import Player


HOURS_8 = dt.timedelta(hours=8)
HOURS_24 = dt.timedelta(hours=24)
VALID_BS_URL = 'https://www.backstabbr.com/game/4917371326693376'
VALID_WD_URL = 'https://webdiplomacy.net/board.php?gameID=340030'
NOTE = 'Played on the wooden board'

SMALL_JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xdb\x00C\x00\x03\x02\x02\x02\x02\x02\x03\x02\x02\x02\x03\x03\x03\x03\x04\x06\x04\x04\x04\x04\x04\x08\x06\x06\x05\x06\t\x08\n\n\t\x08\t\t\n\x0c\x0f\x0c\n\x0b\x0e\x0b\t\t\r\x11\r\x0e\x0f\x10\x10\x11\x10\n\x0c\x12\x13\x12\x10\x13\x0f\x10\x10\x10\xff\xc9\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xcc\x00\x06\x00\x10\x10\x05\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xd2\xcf \xff\xd9'


class GameViewTests(TestCase):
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

        # A superuser
        cls.USERNAME1 = 'superuser'
        cls.PWORD1 = 'l33tPw0rd'
        u1 = User.objects.create_user(username=cls.USERNAME1,
                                      password=cls.PWORD1,
                                      is_superuser=True)
        u1.save()

        today = dt.date.today()
        # Published Tournament so it's visible to all
        # This one has Secret draw votes
        cls.t1 = Tournament.objects.create(name='t1',
                                           start_date=today,
                                           end_date=today + HOURS_24,
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system=T_SCORING_SYSTEMS[0].name,
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           is_published=True)
        # One DIAS round, with 1 game
        cls.r1 = Round.objects.create(tournament=cls.t1,
                                      scoring_system=G_SCORING_SYSTEMS[0].name,
                                      dias=True,
                                      start=dt.datetime.combine(cls.t1.start_date,
                                                                dt.time(hour=8,
                                                                        tzinfo=dt.timezone.utc)))
        cls.g1 = Game.objects.create(name='Game1',
                                     started_at=cls.r1.start,
                                     the_round=cls.r1,
                                     the_set=GameSet.objects.first(),
                                     notes=NOTE)
        # And one non-DIAS round, with 1 game
        r = Round.objects.create(tournament=cls.t1,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=False,
                                 start=dt.datetime.combine(cls.t1.start_date,
                                                           dt.time(hour=17,
                                                                   tzinfo=dt.timezone.utc)))
        cls.g2 = Game.objects.create(name='Game2',
                                     started_at=r.start,
                                     the_round=r,
                                     the_set=GameSet.objects.first())
        # Published Tournament so it's visible to all
        # This one has Count draw votes
        cls.t2 = Tournament.objects.create(name='t2',
                                           start_date=today,
                                           end_date=today + HOURS_24,
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system=T_SCORING_SYSTEMS[0].name,
                                           draw_secrecy=DrawSecrecy.COUNTS,
                                           is_published=True)
        # One DIAS round, with 1 game
        r = Round.objects.create(tournament=cls.t2,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=True,
                                 start=dt.datetime.combine(cls.t2.start_date,
                                                           dt.time(hour=8,
                                                                   tzinfo=dt.timezone.utc)))
        cls.g3 = Game.objects.create(name='Game3',
                                     started_at=r.start,
                                     the_round=r,
                                     the_set=GameSet.objects.first())
        # And one non-DIAS round, with 1 game
        r = Round.objects.create(tournament=cls.t2,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=False,
                                 start=dt.datetime.combine(cls.t2.start_date,
                                                           dt.time(hour=17,
                                                                   tzinfo=dt.timezone.utc)))
        cls.g4 = Game.objects.create(name='Game4',
                                     started_at=r.start,
                                     the_round=r,
                                     the_set=GameSet.objects.first())

        # Default SC ownerships, used to test post of sc ownerships
        cls.default_owners = {'Ankara': cls.turkey,
                              'Belgium': cls.france,
                              'Berlin': cls.germany,
                              'Brest': cls.france,
                              'Budapest': cls.austria,
                              'Bulgaria': cls.turkey,
                              'Constantinople': cls.turkey,
                              'Denmark': cls.germany,
                              'Edinburgh': cls.england,
                              'Greece': cls.austria,
                              'Holland': cls.germany,
                              'Kiel': cls.germany,
                              'Liverpool': cls.england,
                              'London': cls.england,
                              'Marseilles': cls.france,
                              'Moscow': cls.russia,
                              'Munich': cls.germany,
                              'Naples': cls.italy,
                              'Norway': cls.england,
                              'Paris': cls.france,
                              'Portugal': cls.france,
                              'Rome': cls.italy,
                              'Rumania': cls.russia,
                              'Serbia': cls.austria,
                              'Sevastapol': cls.russia,
                              'Smyrna': cls.turkey,
                              'Spain': cls.france,
                              'St.Petersburg': cls.russia,
                              'Sweden': cls.russia,
                              'Trieste': cls.austria,
                              'Tunis': cls.italy,
                              'Venice': cls.italy,
                              'Vienna': cls.austria,
                              'Warsaw': cls.russia}

    def test_detail(self):
        self.assertEqual(self.g1.notes, NOTE)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, NOTE)
        self.assertTemplateUsed(response, 'games/detail.html')

    def test_detail_draw_vote_links(self):
        u = User.objects.create_user(username='draw_voter', password='pw')
        url = reverse('game_detail', args=(self.t1.pk, self.g1.name))
        self.client.login(username='draw_voter', password='pw')
        response = self.client.get(url, secure=True)
        self.assertNotContains(response, reverse('draw_vote', args=(self.t1.pk, self.g1.name)))
        u.user_permissions.add(Permission.objects.get(codename='add_drawproposal'))
        response = self.client.get(url, secure=True)
        self.assertContains(response, reverse('draw_vote', args=(self.t1.pk, self.g1.name)))
        self.assertContains(response, reverse('concession', args=(self.t1.pk, self.g1.name)))

    def test_detail_no_powers(self):
        """Add some GamePlayers, but don't assign powers"""
        p1 = Player.objects.create(first_name='Abbey', last_name='Artichoke')
        TournamentPlayer.objects.create(player=p1, tournament=self.t1)
        RoundPlayer.objects.create(player=p1, the_round=self.r1)
        GamePlayer.objects.create(player=p1, game=self.g1)
        p2 = Player.objects.create(first_name='Brian', last_name='Balderdash')
        TournamentPlayer.objects.create(player=p2, tournament=self.t1)
        RoundPlayer.objects.create(player=p2, the_round=self.r1)
        GamePlayer.objects.create(player=p2, game=self.g1)
        p3 = Player.objects.create(first_name='Charlene', last_name='Cat')
        TournamentPlayer.objects.create(player=p3, tournament=self.t1)
        RoundPlayer.objects.create(player=p3, the_round=self.r1)
        GamePlayer.objects.create(player=p3, game=self.g1)
        p4 = Player.objects.create(first_name='Doug', last_name='Dog')
        TournamentPlayer.objects.create(player=p4, tournament=self.t1)
        RoundPlayer.objects.create(player=p4, the_round=self.r1)
        GamePlayer.objects.create(player=p4, game=self.g1)
        p5 = Player.objects.create(first_name='Eliza', last_name='Elephant')
        TournamentPlayer.objects.create(player=p5, tournament=self.t1)
        RoundPlayer.objects.create(player=p5, the_round=self.r1)
        GamePlayer.objects.create(player=p5, game=self.g1)
        p6 = Player.objects.create(first_name='Freddie', last_name='Femur')
        TournamentPlayer.objects.create(player=p6, tournament=self.t1)
        RoundPlayer.objects.create(player=p6, the_round=self.r1)
        GamePlayer.objects.create(player=p6, game=self.g1)
        p7 = Player.objects.create(first_name='Ginny', last_name='Grape')
        TournamentPlayer.objects.create(player=p7, tournament=self.t1)
        RoundPlayer.objects.create(player=p7, the_round=self.r1)
        GamePlayer.objects.create(player=p7, game=self.g1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()

    def test_detail_data_entry_links_need_powers(self):
        """Links that need powers are replaced by a note until every player has one"""
        g = Game.objects.create(name='NoPowers',
                                started_at=self.r1.start,
                                the_round=self.r1,
                                the_set=GameSet.objects.first())
        GamePlayer.objects.create(player=Player.objects.create(first_name='Ann', last_name='Assigned'),
                                  game=g,
                                  power=self.austria)
        gp = GamePlayer.objects.create(player=Player.objects.create(first_name='Uma', last_name='Unassigned'),
                                       game=g)
        url = reverse('game_detail', args=(self.t1.pk, g.name))
        power_urls = [reverse(url_name, args=(self.t1.pk, g.name))
                      for url_name in ['enter_scs', 'enter_sc_owners', 'draw_vote', 'concession']]
        assign_url = reverse('seed_games', args=(self.t1.pk, self.r1.number()))
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(url, secure=True)
        self.assertContains(response, 'Not every player has been assigned a power yet.')
        self.assertContains(response, f'<a href="{assign_url}">assign the powers</a>')
        for power_url in power_urls:
            self.assertNotContains(response, power_url)
        # Unaffected by powers
        self.assertContains(response, reverse('add_game_image', args=(self.t1.pk, g.name)))
        gp.power = self.england
        gp.save(update_fields=['power'])
        response = self.client.get(url, secure=True)
        self.assertNotContains(response, 'Not every player has been assigned a power yet.')
        for power_url in power_urls:
            self.assertContains(response, power_url)
        # Clean up
        g.delete()

    def test_detail_non_existent_game(self):
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, 'Game42')),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_detail_draws(self):
        self.assertEqual(self.g3.drawproposal_set.count(), 0)
        # Concession to Germany
        dp = DrawProposal.objects.create(game=self.g3,
                                         year=1901,
                                         season=Seasons.SPRING,
                                         proposer=self.germany,
                                         votes_in_favour=1)
        dp.drawing_powers.add(self.germany)
        # 7-way draw
        dp = DrawProposal.objects.create(game=self.g3,
                                         year=1901,
                                         season=Seasons.SPRING)
        dp.drawing_powers.add(self.austria)
        dp.drawing_powers.add(self.england)
        dp.drawing_powers.add(self.france)
        dp.drawing_powers.add(self.germany)
        dp.drawing_powers.add(self.italy)
        dp.drawing_powers.add(self.russia)
        dp.drawing_powers.add(self.turkey)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t2.pk, self.g3.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/detail.html')
        # Cleanup
        self.g3.drawproposal_set.all().delete()

    def test_detail_no_scrape_link(self):
        self.assertEqual(self.g1.external_url, '')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertNotContains(response, 'from Backstabbr')
        self.assertTemplateUsed(response, 'games/detail.html')

    def test_detail_scrape_bs_link(self):
        # Give g1 a backstabbr URL
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertContains(response, 'from Backstabbr')
        self.assertContains(response,
                            f'action="{reverse("scrape_external_site", args=(self.t1.pk, self.g1.name))}"')
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])

    def test_detail_scrape_wd_link(self):
        # Give g1 a webdip URL
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertContains(response, 'from Backstabbr')
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])

    def test_detail_show_url(self):
        self.assertIs(False, self.t1.delay_game_url_publication)
        self.assertEqual(self.g1.external_url, '')
        # Give g1 a backstabbr URL
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, VALID_BS_URL)
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])

    def test_detail_dont_show_url(self):
        self.assertIs(False, self.t1.delay_game_url_publication)
        self.assertEqual(self.g1.external_url, '')
        # Give g1 a backstabbr URL
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        # Delay publication for t1
        self.t1.delay_game_url_publication = True
        self.t1.save(update_fields=['delay_game_url_publication'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertNotContains(response, VALID_BS_URL.encode('utf-8'))
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.t1.delay_game_url_publication = False
        self.t1.save(update_fields=['delay_game_url_publication'])

    def test_detail_no_aar_link(self):
        self.assertEqual(self.g1.is_finished, False)
        self.g1.is_finished = True
        self.g1.save(update_fields=['is_finished'])
        # Game.result_str() needs GamePlayers. Add them without AARs
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey, score=7)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.england, score=2)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.russia, score=6)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany, score=4)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.austria, score=1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.france, score=3)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.italy, score=5)
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertNotContains(response, 'After Action Report')
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()
        self.g1.is_finished = False
        self.g1.save(update_fields=['is_finished'])

    def test_detail_aar_link(self):
        # Add a GamePlayer with an AAR
        p = Player.objects.create(first_name='Thor', last_name='Odinson')
        TournamentPlayer.objects.create(tournament=self.t1, player=p)
        RoundPlayer.objects.create(the_round=self.r1, player=p)
        GamePlayer.objects.create(game=self.g1,
                                  player=p,
                                  power=self.italy,
                                  after_action_report='I died')
        response = self.client.get(reverse('game_detail',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertContains(response, 'After Action Report')
        self.assertTemplateUsed(response, 'games/detail.html')
        # Clean up
        p.delete()

    def test_aar(self):
        # Add a GamePlayer with an AAR
        p = Player.objects.create(first_name='Thor', last_name='Odinson')
        TournamentPlayer.objects.create(tournament=self.t1, player=p)
        RoundPlayer.objects.create(the_round=self.r1, player=p)
        GamePlayer.objects.create(game=self.g1, player=p, after_action_report='I died')
        response = self.client.get(reverse('aar',
                                           args=(self.t1.pk, self.g1.name, p.pk)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/aar.html')
        # Clean up
        p.delete()

    def test_non_existent_aar(self):
        # Add a GamePlayer without an AAR
        p = Player.objects.create(first_name='Thor', last_name='Odinson')
        TournamentPlayer.objects.create(tournament=self.t1, player=p)
        RoundPlayer.objects.create(the_round=self.r1, player=p)
        GamePlayer.objects.create(game=self.g1, player=p)
        response = self.client.get(reverse('aar',
                                           args=(self.t1.pk, self.g1.name, p.pk)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Clean up
        p.delete()

    def test_aar_non_player(self):
        """Try to retrieve an AAR from somebody who didn't play the Game"""
        p = Player.objects.create(first_name='Thor', last_name='Odinson')
        response = self.client.get(reverse('aar',
                                           args=(self.t1.pk, self.g1.name, p.pk)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
        # Clean up
        p.delete()

    def test_sc_chart_no_players(self):
        response = self.client.get(reverse('game_sc_chart',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')

    def test_sc_chart_no_powers(self):
        """GamePlayers exist but don't have powers assigned"""
        self.assertEqual(self.g1.gameplayer_set.count(), 0)
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1)
        GamePlayer.objects.create(player=p2, game=self.g1)
        GamePlayer.objects.create(player=p3, game=self.g1)
        GamePlayer.objects.create(player=p4, game=self.g1)
        GamePlayer.objects.create(player=p5, game=self.g1)
        GamePlayer.objects.create(player=p6, game=self.g1)
        GamePlayer.objects.create(player=p7, game=self.g1)
        response = self.client.get(reverse('game_sc_chart',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')
        # Cleanup
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()

    def test_sc_chart(self):
        """GamePlayers exist with powers assigned"""
        self.assertEqual(self.g1.gameplayer_set.count(), 0)
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey, score=7)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.england, score=2)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.russia, score=6)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany, score=4)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.austria, score=1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.france, score=3)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.italy, score=5)
        response = self.client.get(reverse('game_sc_chart',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')
        # Cleanup
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()

    def test_sc_chart_gap_year(self):
        self.assertEqual(self.g1.centrecount_set.filter(year=1903).count(), 0)
        # Add some pre-existing CentreCounts for 1903, but skip 1901 and 1902
        CentreCount.objects.create(game=self.g1, year=1903, power=self.austria, count=0)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.england, count=5)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.france, count=5)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.germany, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.italy, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.russia, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.turkey, count=6)
        # Add a CentreCount for just one eliminated power in 1902
        CentreCount.objects.create(game=self.g1, year=1902, power=self.austria, count=0)
        response = self.client.get(reverse('game_sc_chart',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')
        # Clean up
        self.g1.centrecount_set.filter(year=1902).delete()
        self.g1.centrecount_set.filter(year=1903).delete()

    def test_sc_chart_refresh(self):
        response = self.client.get(reverse('game_sc_chart_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')

    def test_sc_chart_refresh_after_end(self):
        self.assertIs(False, self.g1.is_finished)
        self.g1.is_finished = True
        self.g1.save()
        # Game.result_str() needs GamePlayers
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey, score=7)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.england, score=2)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.russia, score=6)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany, score=4)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.austria, score=1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.france, score=3)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.italy, score=5)
        response = self.client.get(reverse('game_sc_chart_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'games/sc_count.html')
        # Clean up
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()
        self.g1.is_finished = False
        self.g1.save()

    def test_change_game_not_logged_in(self):
        response = self.client.get(reverse('change_game',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_change_game(self):
        r = self.g1.the_round
        self.assertEqual(r.game_set.count(), 1)
        # Add another Game
        g = Game.objects.create(name='Game2',
                                started_at=r.start,
                                the_round=r,
                                the_set=GameSet.objects.first())
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        url = reverse('change_game', args=(self.t1.pk, self.g1.name))
        response = self.client.get(url, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'form-1')
        self.assertTemplateUsed(response, 'rounds/create_games.html')
        # The form should be submitted back to this page, not the round's create_games page
        self.assertContains(response, f'<form method="post" action="{url}">')
        # Clean up
        g.delete()

    def test_enter_scs_not_logged_in(self):
        response = self.client.get(reverse('enter_scs',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_enter_scs(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_scs',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_counts_form.html')
        # The year cell of each row, and the "eliminated" label, should be row headings
        formset = response.context['formset']
        self.assertContains(response, '<th scope="row">', count=formset.total_form_count() + 1)
        self.assertContains(response, '<th scope="col">', count=len(formset.forms[0].visible_fields()))

    def test_post_enter_scs(self):
        self.assertIs(False, self.g1.is_finished)
        counts = {1907: {self.austria: 5,
                         self.england: 5,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 5,
                         self.russia: 4,
                         self.turkey: 5},
                  1909: {self.austria: 6,
                         self.england: 6,
                         self.france: 4,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 9,
                         self.turkey: 0},
                  1910: {self.austria: 7,
                         self.england: 7,
                         self.france: 4,
                         self.germany: 4,
                         self.italy: 4,
                         self.russia: 8,
                         self.turkey: 0},
                  1911: {self.italy: 0},
                  1912: {self.austria: 9,
                         self.england: 9,
                         self.france: 4,
                         self.germany: 3,
                         self.italy: 0,
                         self.russia: 9,
                         self.turkey: 0}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '5',
                'scs-INITIAL_FORMS': '0',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': '1908',
                'end-is_finished': 'ok'}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Chart page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_chart', args=(self.t1.pk, self.g1.name)))
        # And the CentreCounts should be added
        for year, dots in counts.items():
            with self.subTest(year=year):
                ccs = CentreCount.objects.filter(game=self.g1, year=year)
                if year == 1911:
                    self.assertEqual(ccs.count(), 1)
                else:
                    self.assertEqual(ccs.count(), 7)
                for p, c in dots.items():
                    with self.subTest(year=year, power=p):
                        self.assertEqual(ccs.get(power=p).count, c)
        # Turkey should be eliminated in 1908
        cc = CentreCount.objects.get(game=self.g1, year=1908, power=self.turkey)
        self.assertEqual(cc.count, 0)
        # Game should now be finished
        self.g1.refresh_from_db()
        self.assertIs(True, self.g1.is_finished)
        # Clean up
        for year in counts.keys():
            ccs = CentreCount.objects.filter(game=self.g1, year=year)
            ccs.delete()
        cc.delete()
        self.g1.is_finished = False
        self.g1.save(update_fields=['is_finished'])

    def test_post_un_end(self):
        self.assertIs(False, self.g1.is_finished)
        self.g1.is_finished = True
        self.g1.save(update_fields=['is_finished'])
        counts = {1912: {self.austria: 9,
                         self.england: 9,
                         self.france: 3,
                         self.germany: 3,
                         self.italy: 3,
                         self.russia: 7,
                         self.turkey: 0}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '4',
                'scs-INITIAL_FORMS': '0',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': '1908',
                'end-is_finished': ''}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Chart page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_chart', args=(self.t1.pk, self.g1.name)))
        # And the CentreCounts should be added
        for year, dots in counts.items():
            with self.subTest(year=year):
                ccs = CentreCount.objects.filter(game=self.g1, year=year)
                self.assertEqual(ccs.count(), 7)
                for p, c in dots.items():
                    with self.subTest(year=year, power=p):
                        self.assertEqual(ccs.get(power=p).count, c)
        # Turkey should be eliminated in 1908
        cc = CentreCount.objects.get(game=self.g1, year=1908, power=self.turkey)
        self.assertEqual(cc.count, 0)
        # Game should now not be finished
        self.g1.refresh_from_db()
        self.assertIs(False, self.g1.is_finished)
        # Clean up
        for year in counts.keys():
            ccs = CentreCount.objects.filter(game=self.g1, year=year)
            ccs.delete()
        cc.delete()

    def test_post_enter_scs_modify(self):
        self.assertEqual(CentreCount.objects.filter(game=self.g1, year=1907).count(), 0)
        self.assertEqual(CentreCount.objects.filter(game=self.g1, year=1908).count(), 0)
        # Add some pre-existing CentreCounts for Game1, including an elimination
        CentreCount.objects.create(game=self.g1, year=1907, power=self.austria, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.england, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.france, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.germany, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.italy, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.russia, count=5)
        CentreCount.objects.create(game=self.g1, year=1907, power=self.turkey, count=4)

        CentreCount.objects.create(game=self.g1, year=1908, power=self.austria, count=6)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.england, count=0)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.france, count=6)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.germany, count=6)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.italy, count=6)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.russia, count=4)
        CentreCount.objects.create(game=self.g1, year=1908, power=self.turkey, count=6)
        counts = {1901: {self.austria: 5,
                         self.england: 4,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 5,
                         self.turkey: 4},
                  1907: {self.austria: 5,
                         self.england: 5,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 5,
                         self.russia: 5,
                         self.turkey: 4},
                  1908: {self.austria: 5,
                         self.england: 0,
                         self.france: 6,
                         self.germany: 6,
                         self.italy: 7,
                         self.russia: 4,
                         self.turkey: 6}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '6',
                'scs-INITIAL_FORMS': '2',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '1908',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': ''}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Chart page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_chart', args=(self.t1.pk, self.g1.name)))
        # And the CentreCounts should be updated
        for year, dots in counts.items():
            with self.subTest(year=year):
                ccs = CentreCount.objects.filter(game=self.g1, year=year)
                self.assertEqual(ccs.count(), 7)
                for p, c in dots.items():
                    with self.subTest(year=year, power=p):
                        self.assertEqual(ccs.get(power=p).count, c)
        count_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == CHANGE
                            and {'changed': {'fields': ['Count']}} in json.loads(entry.change_message)
                            for entry in count_entries))
        # Clean up
        for year in counts.keys():
            ccs = CentreCount.objects.filter(game=self.g1, year=year)
            ccs.delete()

    def test_post_enter_scs_too_many(self):
        counts = {1907: {self.austria: 5,
                         self.england: 5,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 5,
                         self.russia: 4,
                         self.turkey: 5},
                  1909: {self.austria: 6,
                         self.england: 6,
                         self.france: 4,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 5,
                         self.turkey: 4},
                  1910: {self.austria: 7,
                         self.england: 7,
                         self.france: 4,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 4,
                         self.turkey: 4},
                  1911: {self.austria: 8,
                         self.england: 8,
                         self.france: 3,
                         self.germany: 4,
                         self.italy: 3,
                         self.russia: 4,
                         self.turkey: 4},
                  1912: {self.austria: 9,
                         self.england: 9,
                         self.france: 3,
                         self.germany: 3,
                         self.italy: 3,
                         self.russia: 3,
                         self.turkey: 4}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '4',
                'scs-INITIAL_FORMS': '0',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': ''}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Should get an error for the year with too many total SCs
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_counts_form.html')
        # One form-wide error in the 1910 form, because the SC total is 35
        self.assertEqual(response.context['formset'].total_error_count(), 1)
        # ... which should be shown in a table cell
        self.assertContains(response, '<td><ul class="errorlist nonfield">', count=1)

    def test_post_enter_scs_zombie(self):
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1907).exists())
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1908).exists())
        counts = {1907: {self.austria: 5,
                         self.england: 5,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 5,
                         self.russia: 4,
                         self.turkey: 5},
                  1908: {self.austria: 6,
                         self.england: 6,
                         self.france: 4,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 5,
                         self.turkey: 4}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '4',
                'scs-INITIAL_FORMS': '0',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '1908',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': ''}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Should get an error for the year with too many total SCs
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_counts_form.html')
        # Italy died in 1908, but also had 4 SCs
        self.assertIn(str(self.italy), response.context['death_form'].errors.keys())
        err = response.context['death_form'].errors.as_data()[str(self.italy)][0]
        self.assertEqual(err.code, 'eliminated_power_has_supply_centres')
        self.assertEqual(err.params['year'], 1908)
        self.assertEqual(err.params['count'], 4)
        # No new CentreCounts should have been created
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1907).exists())
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1908).exists())

    def test_post_enter_scs_zombie_2(self):
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1907).exists())
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1908).exists())
        counts = {1907: {self.austria: 5,
                         self.england: 5,
                         self.france: 5,
                         self.germany: 5,
                         self.italy: 5,
                         self.russia: 0,
                         self.turkey: 9},
                  1908: {self.austria: 6,
                         self.england: 6,
                         self.france: 4,
                         self.germany: 5,
                         self.italy: 4,
                         self.russia: 1,
                         self.turkey: 8}}
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'scs-TOTAL_FORMS': '4',
                'scs-INITIAL_FORMS': '0',
                'scs-MAX_NUM_FORMS': '1000',
                'scs-MIN_NUM_FORMS': '0',
                f'death-{str(self.austria)}': '',
                f'death-{str(self.england)}': '',
                f'death-{str(self.france)}': '',
                f'death-{str(self.germany)}': '',
                f'death-{str(self.italy)}': '',
                f'death-{str(self.russia)}': '',
                f'death-{str(self.turkey)}': ''}
        for n, (y, dots) in enumerate(counts.items()):
            data[f'scs-{n}-year'] = str(y)
            for p, c in dots.items():
                data[f'scs-{n}-{str(p)}'] = str(c)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_scs', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Should get an error for Russia recovering from an elimination
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_counts_form.html')
        self.assertEqual(response.context['formset'].total_error_count(), 1)
        # No new CentreCounts should have been created
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1907).exists())
        self.assertFalse(CentreCount.objects.filter(game=self.g1, year=1908).exists())

    def test_sc_owners(self):
        response = self.client.get(reverse('game_sc_owners',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners.html')

    def test_sc_owners_refresh(self):
        response = self.client.get(reverse('game_sc_owners_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners.html')

    def test_sc_owners_refresh_after_end(self):
        self.assertIs(False, self.g1.is_finished)
        self.g1.is_finished = True
        self.g1.save()
        # Game.result_str() needs GamePlayers
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey, score=7)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.england, score=2)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.russia, score=6)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany, score=4)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.austria, score=1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.france, score=3)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.italy, score=5)
        response = self.client.get(reverse('game_sc_owners_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'games/sc_owners.html')
        # Clean up
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()
        self.g1.is_finished = False
        self.g1.save()

    def test_sc_owners_redirect(self):
        # TODO assert that overview 2 is SC owners
        self.assertEqual(self.g1.final_year(), 1900)
        # Add centrecounts for a later year
        CentreCount.objects.create(game=self.g1, year=1902, power=self.austria, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.england, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.france, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.germany, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.italy, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.russia, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.turkey, count=4)
        response = self.client.get(reverse('game_overview_2',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners.html')
        # Cleanup
        self.g1.centrecount_set.filter(year=1902).delete()

    def test_sc_owners_with_gap_year(self):
        self.assertEqual(self.g1.centrecount_set.filter(year=1902).count(), 0)
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1903).count(), 0)
        self.assertEqual(self.g1.centrecount_set.filter(year=1903).count(), 0)
        # Add SC ownerships for 1903, skipping 1901 and 1902
        for sc, p in self.default_owners.items():
            SupplyCentreOwnership.objects.create(game=self.g1,
                                                 sc=SupplyCentre.objects.get(name=sc),
                                                 owner=p,
                                                 year=1903)
        self.g1.create_or_update_sc_counts_from_ownerships(1903)
        # Add just CentreCounts (no ownerships) for 1902
        CentreCount.objects.create(game=self.g1, year=1902, power=self.austria, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.england, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.france, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.germany, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.italy, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.russia, count=5)
        CentreCount.objects.create(game=self.g1, year=1902, power=self.turkey, count=4)
        response = self.client.get(reverse('game_sc_owners',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners.html')
        # Clean up
        self.g1.supplycentreownership_set.filter(year=1903).delete()
        self.g1.centrecount_set.filter(year=1903).delete()
        self.g1.centrecount_set.filter(year=1902).delete()

    def test_enter_sc_owners_not_logged_in(self):
        response = self.client.get(reverse('enter_sc_owners',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_enter_sc_owners(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_sc_owners',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners_form.html')

    def test_enter_sc_owners_fixed_end(self):
        r = self.g1.the_round
        self.assertIsNone(r.final_year)
        r.final_year = 1905
        r.save(update_fields=['final_year'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('enter_sc_owners',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners_form.html')
        # Validate the number of empty rows
        # Header, 1900, plus 5 empty rows (1901..1905)
        self.assertEqual(response.content.count(b'</tr>'), 1 + 1 + 5)
        # Clean up
        r.final_year = None
        r.save(update_fields=['final_year'])

    def test_post_enter_sc_owners(self):
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 0)
        self.assertEqual(self.g1.centrecount_set.filter(year=1907).count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'form-TOTAL_FORMS': '5',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0'}
        for n, year in enumerate([1907]):
            data[f'form-{n}-year'] = str(year)
            for sc, p in self.default_owners.items():
                data[f'form-{n}-{sc}'] = str(p.id)
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_sc_owners', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Owners page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_owners', args=(self.t1.pk, self.g1.name)))
        # TODO And the appropriate SupplyCentreOwnerships should have been created
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 34)
        self.assertEqual(self.g1.centrecount_set.filter(year=1907).count(), 7)
        owner_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == ADDITION
                    and {'form': {'name': 'SCOwnerForm'}} in json.loads(entry.change_message)
                    for entry in owner_entries))
        # Clean up
        self.g1.supplycentreownership_set.filter(year=1907).delete()
        self.g1.centrecount_set.filter(year=1907).delete()

    def test_post_enter_sc_owners_modify(self):
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 0)
        self.assertEqual(self.g1.centrecount_set.filter(year=1907).count(), 0)
        # Add 1907 SupplyCentreOwnerships
        # Serbia and Rumania neutral, remainder as listed above
        for sc, p in self.default_owners.items():
            if (sc != 'Serbia') and (sc != 'Rumania'):
                SupplyCentreOwnership.objects.create(game=self.g1,
                                                     sc=SupplyCentre.objects.get(name=sc),
                                                     owner=p,
                                                     year=1907)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'form-TOTAL_FORMS': '5',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0'}
        for n, year in enumerate([1907]):
            data[f'form-{n}-year'] = str(year)
            for sc, p in self.default_owners.items():
                data[f'form-{n}-{sc}'] = str(p.id)
        # Include a blank row
        n += 1
        data[f'form-{n}-year'] = ''
        for sc, p in self.default_owners.items():
            data[f'form-{n}-{sc}'] = ''
        # Now change the ownership of Trieste
        data['form-0-Trieste'] = str(self.italy.id)
        # And make Greece and Rumania neutral
        data['form-0-Greece'] = ''
        data['form-0-Rumania'] = ''
        # Serbia will be changed from neutral to Austrian
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_sc_owners', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Owners page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_owners', args=(self.t1.pk, self.g1.name)))
        # And the appropriate SupplyCentreOwnerships should have been updated/deleted
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 32)
        self.assertEqual(self.g1.centrecount_set.filter(year=1907).count(), 7)
        sc = SupplyCentre.objects.get(name='Serbia')
        self.assertEqual(self.g1.supplycentreownership_set.get(year=1907, sc=sc).owner, self.austria)
        sc = SupplyCentre.objects.get(name='Trieste')
        self.assertEqual(self.g1.supplycentreownership_set.get(year=1907, sc=sc).owner, self.italy)
        sc = SupplyCentre.objects.get(name='Greece')
        self.assertFalse(self.g1.supplycentreownership_set.filter(year=1907, sc=sc).exists())
        sc = SupplyCentre.objects.get(name='Rumania')
        self.assertFalse(self.g1.supplycentreownership_set.filter(year=1907, sc=sc).exists())
        owner_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == CHANGE
                    and {'changed': {'fields': ['Owner']}} in json.loads(entry.change_message)
                    for entry in owner_entries))
        self.assertTrue(any(entry.action_flag == DELETION
                    and {'form': {'name': 'SCOwnerForm'}} in json.loads(entry.change_message)
                    for entry in owner_entries))
        # Clean up
        self.g1.supplycentreownership_set.filter(year=1907).delete()
        self.g1.centrecount_set.filter(year=1907).delete()

    def test_post_enter_sc_owners_all_neutral(self):
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 0)
        self.assertEqual(self.g1.centrecount_set.filter(year=1907).count(), 0)
        # Create some CentreCounts for 1907
        ccs = {self.austria: 6,
               self.england: 0,
               self.france: 0,
               self.germany: 0,
               self.italy: 16,
               self.russia: 0,
               self.turkey: 0,
        }
        for p, count in ccs.items():
            CentreCount.objects.create(game=self.g1,
                                       power=p,
                                       year=1907,
                                       count=count)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'form-TOTAL_FORMS': '5',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0'}
        for n, year in enumerate([1907]):
            data[f'form-{n}-year'] = str(year)
            for sc, p in self.default_owners.items():
                data[f'form-{n}-{sc}'] = ''
        data_enc = urlencode(data)
        response = self.client.post(reverse('enter_sc_owners', args=(self.t1.pk, self.g1.name)),
                                    data_enc,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the SC Owners page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_sc_owners', args=(self.t1.pk, self.g1.name)))
        # There should still be no SupplyCentreOwnerships
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1907).count(), 0)
        # and the seven CentreCounts we added at the start
        for p, count in ccs.items():
            self.assertEqual(self.g1.centrecount_set.get(year=1907, power=p).count, count)
        # Clean up
        self.g1.centrecount_set.filter(year=1907).delete()

    def test_current_game_image(self):
        response = self.client.get(reverse('current_game_image',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/image.html')

    def test_current_game_image_after_end(self):
        self.assertIs(False, self.g1.is_finished)
        self.g1.is_finished = True
        self.g1.save()
        response = self.client.get(reverse('current_game_image',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'games/image.html')
        # Clean up
        self.g1.is_finished = False
        self.g1.save()

    def test_game_image(self):
        response = self.client.get(reverse('game_image',
                                           args=(self.t1.pk, self.g1.name, 'S1901M')),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/image.html')

    def test_game_image_invalid1(self):
        """Year too early"""
        response = self.client.get(reverse('game_image',
                                           args=(self.t1.pk, self.g1.name, 'S1900M')),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_game_image_invalid2(self):
        """Invalid season/phase combo"""
        response = self.client.get(reverse('game_image',
                                           args=(self.t1.pk, self.g1.name, 'S1901A')),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_timelapse(self):
        response = self.client.get(reverse('game_timelapse',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/image.html')

    def test_game_image_seq(self):
        response = self.client.get(reverse('game_image_seq',
                                           args=(self.t1.pk, self.g1.name, 'S1901M')),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/image.html')

    def test_add_position_not_logged_in(self):
        response = self.client.get(reverse('add_game_image',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_add_position(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('add_game_image',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/add_image.html')

    def test_add_position_post_logs_image(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {'game': str(self.g1.pk),
                'year': '1902',
                'season': Seasons.SPRING,
                'phase': 'M',
                'image': SimpleUploadedFile('position.jpg',
                                            SMALL_JPEG,
                                            content_type='image/jpeg')}
        response = self.client.post(reverse('add_game_image',
                                            args=(self.t1.pk, self.g1.name)),
                                    data,
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any(entry.action_flag == ADDITION
                            and {'form': {'name': 'GameImageForm'}} in json.loads(entry.change_message)
                            for entry in LogEntry.objects.filter(user__username=self.USERNAME1)))

    def test_news(self):
        response = self.client.get(reverse('game_news',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info.html')

    def test_news_for_year(self):
        p1 = Player.objects.create(first_name='Abbey', last_name='Artichoke')
        TournamentPlayer.objects.create(player=p1, tournament=self.t1)
        RoundPlayer.objects.create(player=p1, the_round=self.r1)
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey)
        p2 = Player.objects.create(first_name='Brian', last_name='Balderdash')
        TournamentPlayer.objects.create(player=p2, tournament=self.t1)
        RoundPlayer.objects.create(player=p2, the_round=self.r1)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.russia)
        p3 = Player.objects.create(first_name='Charlene', last_name='Cat')
        TournamentPlayer.objects.create(player=p3, tournament=self.t1)
        RoundPlayer.objects.create(player=p3, the_round=self.r1)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.italy)
        p4 = Player.objects.create(first_name='Doug', last_name='Dog')
        TournamentPlayer.objects.create(player=p4, tournament=self.t1)
        RoundPlayer.objects.create(player=p4, the_round=self.r1)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany)
        p5 = Player.objects.create(first_name='Eliza', last_name='Elephant')
        TournamentPlayer.objects.create(player=p5, tournament=self.t1)
        RoundPlayer.objects.create(player=p5, the_round=self.r1)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.france)
        p6 = Player.objects.create(first_name='Freddie', last_name='Femur')
        TournamentPlayer.objects.create(player=p6, tournament=self.t1)
        RoundPlayer.objects.create(player=p6, the_round=self.r1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.england)
        p7 = Player.objects.create(first_name='Ginny', last_name='Grape')
        TournamentPlayer.objects.create(player=p7, tournament=self.t1)
        RoundPlayer.objects.create(player=p7, the_round=self.r1)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.austria)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.austria, count=0)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.england, count=5)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.france, count=5)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.germany, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.italy, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.russia, count=6)
        CentreCount.objects.create(game=self.g1, year=1903, power=self.turkey, count=6)
        response = self.client.get(reverse('game_news_for_year',
                                           args=(self.t1.pk, self.g1.name, 1903)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info.html')
        # Cleanup
        self.g1.centrecount_set.filter(year=1903).all().delete()
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()

    def test_news_for_invalid_year(self):
        response = self.client.get(reverse('game_news_for_year',
                                           args=(self.t1.pk, self.g1.name, 1900)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_news_ticker(self):
        response = self.client.get(reverse('game_news_ticker',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info_ticker.html')

    def test_news_ticker_renders_content_lines(self):
        # Ensure game news has real content to render in the ticker loop.
        players = []
        power_player_data = [
            (self.austria, 'Abbey', 'Artichoke', 0),
            (self.england, 'Brian', 'Balderdash', 5),
            (self.france, 'Charlene', 'Cat', 5),
            (self.germany, 'Doug', 'Dog', 6),
            (self.italy, 'Eliza', 'Elephant', 6),
            (self.russia, 'Freddie', 'Femur', 6),
            (self.turkey, 'Ginny', 'Grape', 6),
        ]

        for power, first_name, last_name, count in power_player_data:
            p = Player.objects.create(first_name=first_name, last_name=last_name)
            players.append(p)
            TournamentPlayer.objects.create(player=p, tournament=self.t1)
            RoundPlayer.objects.create(player=p, the_round=self.r1)
            GamePlayer.objects.create(player=p, game=self.g1, power=power)
            CentreCount.objects.create(game=self.g1, year=1903, power=power, count=count)

        response = self.client.get(reverse('game_news_ticker',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info_ticker.html')
        self.assertContains(response, 'Highest SC count')
        # Cleanup
        self.g1.centrecount_set.filter(year=1903).all().delete()
        for p in players:
            p.delete()

    def test_background(self):
        response = self.client.get(reverse('game_background',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info.html')

    def test_background_ticker(self):
        response = self.client.get(reverse('game_background_ticker',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/info_ticker.html')

    def test_ticker(self):
        response = self.client.get(reverse('game_ticker',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('game_news_ticker', args=(self.t1.pk, self.g1.name)))

    def test_draw_vote_not_logged_in(self):
        response = self.client.get(reverse('draw_vote',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_concession_not_logged_in(self):
        response = self.client.get(reverse('concession',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_post_secret_dias_draw_vote(self):
        self.assertEqual(self.g1.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'proposer': str(self.austria)})
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g1.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g1.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g1.drawproposal_set.count(), 1)
        dp = self.g1.drawproposal_set.get()
        self.assertEqual(dp.game, self.g1)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 7)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                self.assertIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.assertIs(False, self.g1.is_finished)
        # Clean up
        dp.delete()

    def test_post_secret_dias_draw_vote_uses_prior_year_survivors(self):
        self.assertEqual(self.g1.drawproposal_set.count(), 0)
        self.assertFalse(self.g1.centrecount_set.filter(year=1902).exists())
        CentreCount.objects.create(power=self.austria, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.england, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.france, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.germany, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.italy, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.russia, game=self.g1, year=1902, count=5)
        CentreCount.objects.create(power=self.turkey, game=self.g1, year=1902, count=4)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'proposer': str(self.austria)})
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g1.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g1.get_absolute_url())
        self.assertEqual(self.g1.drawproposal_set.count(), 1)
        dp = self.g1.drawproposal_set.get()
        self.assertEqual(dp.draw_size(), 7)
        # Cleanup
        dp.delete()
        self.g1.centrecount_set.filter(year=1902).delete()

    def test_post_secret_non_dias_draw_vote(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'powers': [str(self.england), str(self.turkey)],
                          'proposer': str(self.england)}, True)
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g2.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g2.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g2.drawproposal_set.count(), 1)
        dp = self.g2.drawproposal_set.get()
        self.assertEqual(dp.game, self.g2)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.england)
        # Draws in this round are non-DIAS
        self.assertEqual(dp.draw_size(), 2)
        powers = dp.powers()
        for power in [self.england, self.turkey]:
            with self.subTest(power=power):
                self.assertIn(power, powers)
        for power in [self.austria, self.france, self.germany, self.italy, self.russia]:
            with self.subTest(power=power):
                self.assertNotIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.assertIs(False, self.g2.is_finished)
        # Clean up
        dp.delete()

    def test_post_secret_non_dias_draw_vote_rejects_dead_power(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.assertFalse(self.g2.centrecount_set.filter(year=1901).exists())
        CentreCount.objects.create(power=self.austria, game=self.g2, year=1901, count=5)
        CentreCount.objects.create(power=self.england, game=self.g2, year=1901, count=5)
        CentreCount.objects.create(power=self.france, game=self.g2, year=1901, count=5)
        CentreCount.objects.create(power=self.germany, game=self.g2, year=1901, count=10)
        CentreCount.objects.create(power=self.italy, game=self.g2, year=1901, count=0)
        CentreCount.objects.create(power=self.russia, game=self.g2, year=1901, count=5)
        CentreCount.objects.create(power=self.turkey, game=self.g2, year=1901, count=4)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'powers': [str(self.england), str(self.italy)],
                          'proposer': str(self.england)}, True)
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g2.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/vote.html')
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        # Clean up
        self.g2.centrecount_set.filter(year=1901).delete()

    def test_post_secret_non_dias_draw_vote_validation_unknown_field(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'powers': [str(self.england), str(self.turkey)],
                          'proposer': str(self.england)}, True)
        with patch('tournament.game_views.DrawProposal.full_clean',
                   side_effect=ValidationError({'mystery_field': ['oops']})):
            response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g2.name)),
                                        data,
                                        secure=True,
                                        content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/vote.html')
        self.assertContains(response, 'oops')
        self.assertEqual(self.g2.drawproposal_set.count(), 0)

    def test_post_secret_non_dias_draw_vote_validation_non_field_error(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'powers': [str(self.england), str(self.turkey)],
                          'proposer': str(self.england)}, True)
        with patch('tournament.game_views.DrawProposal.full_clean',
                   side_effect=ValidationError('oops')):
            response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g2.name)),
                                        data,
                                        secure=True,
                                        content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/vote.html')
        self.assertContains(response, 'oops')
        self.assertEqual(self.g2.drawproposal_set.count(), 0)

    def test_post_secret_non_dias_draw_vote_passed_updates_scores_after_adding_powers(self):
        t = Tournament.objects.create(name='t_draw_size',
                                      start_date=self.t1.start_date,
                                      end_date=self.t1.end_date,
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system=T_SCORING_SYSTEMS[0].name,
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        r = Round.objects.create(tournament=t,
                                 scoring_system='Draw size',
                                 dias=False,
                                 start=self.r1.start + HOURS_24)
        g = Game.objects.create(name='GameDrawSize',
                                started_at=r.start,
                                the_round=r,
                                the_set=GameSet.objects.first())
        players = []
        try:
            for first_name, last_name, power in [
                    ('Abbey', 'Alpha', self.austria),
                    ('Brian', 'Beta', self.england),
                    ('Carol', 'Gamma', self.france),
                    ('Derek', 'Delta', self.germany),
                    ('Erin', 'Epsilon', self.italy),
                    ('Fiona', 'Zeta', self.russia),
                    ('Gary', 'Eta', self.turkey)]:
                player = Player.objects.create(first_name=first_name,
                                               last_name=last_name)
                players.append(player)
                TournamentPlayer.objects.create(player=player, tournament=t)
                RoundPlayer.objects.create(player=player, the_round=r)
                GamePlayer.objects.create(player=player, game=g, power=power)

            for power, count in {
                    self.austria: 6,
                    self.england: 5,
                    self.france: 6,
                    self.germany: 4,
                    self.italy: 0,
                    self.russia: 0,
                    self.turkey: 0,
                }.items():
                CentreCount.objects.create(power=power,
                                           game=g,
                                           year=1903,
                                           count=count)

            self.client.login(username=self.USERNAME1, password=self.PWORD1)
            data = urlencode({'year': '1904',
                              'season': Seasons.FALL,
                              'passed': True,
                              'powers': [str(self.austria), str(self.france)],
                              'proposer': str(self.austria)}, True)
            response = self.client.post(reverse('draw_vote', args=(t.pk, g.name)),
                                        data,
                                        secure=True,
                                        content_type='application/x-www-form-urlencoded')

            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, g.get_absolute_url())
            self.assertEqual(g.drawproposal_set.count(), 1)
            self.assertEqual(g.gameplayer_set.get(power=self.austria).score, 50.0)
            self.assertEqual(g.gameplayer_set.get(power=self.france).score, 50.0)
            for power in [self.england,
                          self.germany,
                          self.italy,
                          self.russia,
                          self.turkey]:
                with self.subTest(power=power):
                    self.assertEqual(g.gameplayer_set.get(power=power).score, 0.0)
        finally:
            t.delete()

    def test_post_secret_dias_draw_vote_passed(self):
        self.assertEqual(self.g1.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1903',
                          'season': Seasons.SPRING,
                          'passed': True,
                          'proposer': str(self.austria)})
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g1.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g1.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g1.drawproposal_set.count(), 1)
        dp = self.g1.drawproposal_set.get()
        self.assertEqual(dp.game, self.g1)
        self.assertEqual(dp.year, 1903)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 7)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                self.assertIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.g1.refresh_from_db()
        self.assertIs(True, self.g1.is_finished)
        # Clean up
        dp.delete()
        self.g1.is_finished = False
        self.g1.save(update_fields=['is_finished'])
        self.g1.refresh_from_db()

    def test_post_secret_non_dias_draw_vote_passed(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': True,
                          'powers': [str(self.england), str(self.turkey)],
                          'proposer': str(self.austria)}, True)
        response = self.client.post(reverse('draw_vote', args=(self.t1.pk, self.g2.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g2.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g2.drawproposal_set.count(), 1)
        dp = self.g2.drawproposal_set.get()
        self.assertEqual(dp.game, self.g2)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are non-DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 2)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.england, self.turkey]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.g2.refresh_from_db()
        self.assertIs(True, self.g2.is_finished)
        draw_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == ADDITION
                    and {'form': {'name': 'DrawForm'}} in json.loads(entry.change_message)
                    for entry in draw_entries))
        self.assertTrue(any(entry.action_flag == CHANGE
                    and {'changed': {'fields': ['Is finished']}} in json.loads(entry.change_message)
                    for entry in draw_entries))
        # Clean up
        dp.delete()
        self.g2.is_finished = False
        self.g2.save(update_fields=['is_finished'])
        self.g2.refresh_from_db()

    def test_post_counts_dias_draw_vote(self):
        self.assertEqual(self.g3.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'votes_in_favour': 4,
                          'proposer': str(self.austria)})
        response = self.client.post(reverse('draw_vote', args=(self.t2.pk, self.g3.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g3.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g3.drawproposal_set.count(), 1)
        dp = self.g3.drawproposal_set.get()
        self.assertEqual(dp.game, self.g3)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 7)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                self.assertIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 4)
        self.assertIs(False, self.g3.is_finished)
        # Clean up
        dp.delete()

    def test_post_counts_non_dias_draw_vote(self):
        self.assertEqual(self.g4.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'powers': [str(self.england), str(self.turkey)],
                          'votes_in_favour': 4,
                          'proposer': str(self.england)}, True)
        response = self.client.post(reverse('draw_vote', args=(self.t2.pk, self.g4.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g4.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g4.drawproposal_set.count(), 1)
        dp = self.g4.drawproposal_set.get()
        self.assertEqual(dp.game, self.g4)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.england)
        # Draws in this round are non-DIAS
        self.assertEqual(dp.draw_size(), 2)
        powers = dp.powers()
        for power in [self.england, self.turkey]:
            with self.subTest(power=power):
                self.assertIn(power, powers)
        for power in [self.austria, self.france, self.germany, self.italy, self.russia]:
            with self.subTest(power=power):
                self.assertNotIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 4)
        self.assertIs(False, self.g4.is_finished)
        # Clean up
        dp.delete()

    def test_post_counts_dias_draw_vote_passed(self):
        self.assertEqual(self.g3.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'votes_in_favour': 7,
                          'proposer': str(self.austria)})
        response = self.client.post(reverse('draw_vote', args=(self.t2.pk, self.g3.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g3.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g3.drawproposal_set.count(), 1)
        dp = self.g3.drawproposal_set.get()
        self.assertEqual(dp.game, self.g3)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 7)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                self.assertIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 7)
        self.g3.refresh_from_db()
        self.assertIs(True, self.g3.is_finished)
        # Clean up
        dp.delete()
        self.g3.is_finished = False
        self.g3.save(update_fields=['is_finished'])
        self.g3.refresh_from_db()

    def test_post_counts_non_dias_draw_vote_passed(self):
        self.assertEqual(self.g4.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'powers': [str(self.england), str(self.turkey)],
                          'votes_in_favour': 7,
                          'proposer': str(self.austria)}, True)
        response = self.client.post(reverse('draw_vote', args=(self.t2.pk, self.g4.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g4.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g4.drawproposal_set.count(), 1)
        dp = self.g4.drawproposal_set.get()
        self.assertEqual(dp.game, self.g4)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        # Draws in this round are non-DIAS, and all powers are still alive
        self.assertEqual(dp.draw_size(), 2)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.england, self.turkey]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 7)
        self.g4.refresh_from_db()
        self.assertIs(True, self.g4.is_finished)
        # Clean up
        dp.delete()
        self.g4.is_finished = False
        self.g4.save(update_fields=['is_finished'])
        self.g4.refresh_from_db()

    def test_draw_vote(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('draw_vote',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/vote.html')

    def test_post_secret_concession(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': False,
                          'powers': str(self.england),
                          'proposer': str(self.england)}, True)
        response = self.client.post(reverse('concession', args=(self.t1.pk, self.g2.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g2.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g2.drawproposal_set.count(), 1)
        dp = self.g2.drawproposal_set.get()
        self.assertEqual(dp.game, self.g2)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.england)
        self.assertEqual(dp.draw_size(), 1)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.england]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.assertIs(False, self.g2.is_finished)
        # Clean up
        dp.delete()

    def test_post_secret_concession_passed(self):
        self.assertEqual(self.g2.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'passed': True,
                          'powers': str(self.england),
                          'proposer': str(self.austria)}, True)
        response = self.client.post(reverse('concession', args=(self.t1.pk, self.g2.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g2.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g2.drawproposal_set.count(), 1)
        dp = self.g2.drawproposal_set.get()
        self.assertEqual(dp.game, self.g2)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        self.assertEqual(dp.draw_size(), 1)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.england]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament are secret
        self.assertIsNone(dp.votes_in_favour)
        self.g2.refresh_from_db()
        self.assertIs(True, self.g2.is_finished)
        # Clean up
        dp.delete()
        self.g2.is_finished = False
        self.g2.save(update_fields=['is_finished'])
        self.g2.refresh_from_db()

    def test_post_counts_concession(self):
        self.assertEqual(self.g4.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'powers': str(self.turkey),
                          'votes_in_favour': 4,
                          'proposer': str(self.england)}, True)
        response = self.client.post(reverse('concession', args=(self.t2.pk, self.g4.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g4.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g4.drawproposal_set.count(), 1)
        dp = self.g4.drawproposal_set.get()
        self.assertEqual(dp.game, self.g4)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(False, dp.passed)
        self.assertEqual(dp.proposer, self.england)
        self.assertEqual(dp.draw_size(), 1)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.turkey]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 4)
        self.assertIs(False, self.g4.is_finished)
        # Clean up
        dp.delete()

    def test_post_counts_concession_passed(self):
        self.assertEqual(self.g4.drawproposal_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'year': '1902',
                          'season': Seasons.SPRING,
                          'powers': str(self.turkey),
                          'votes_in_favour': 7,
                          'proposer': str(self.austria)}, True)
        response = self.client.post(reverse('concession', args=(self.t2.pk, self.g4.name)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the Game page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.g4.get_absolute_url())
        # And the DrawProposal should be added
        self.assertEqual(self.g4.drawproposal_set.count(), 1)
        dp = self.g4.drawproposal_set.get()
        self.assertEqual(dp.game, self.g4)
        self.assertEqual(dp.year, 1902)
        self.assertEqual(dp.season, Seasons.SPRING)
        self.assertIs(True, dp.passed)
        self.assertEqual(dp.proposer, self.austria)
        self.assertEqual(dp.draw_size(), 1)
        powers = dp.powers()
        for power in GreatPower.objects.all():
            with self.subTest(power=power):
                if power in [self.turkey]:
                    self.assertIn(power, powers)
                else:
                    self.assertNotIn(power, powers)
        # Draws in this tournament reveal the for/against counts
        self.assertEqual(dp.votes_in_favour, 7)
        self.g4.refresh_from_db()
        self.assertIs(True, self.g4.is_finished)
        # Clean up
        dp.delete()
        self.g4.is_finished = False
        self.g4.save(update_fields=['is_finished'])
        self.g4.refresh_from_db()

    def test_concession(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('concession',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/vote.html')

    # test game_views._graph_end_year()
    def test_graph_end_year_finished(self):
        self.assertEqual(self.g1.centrecount_set.filter(year=1905).count(), 0)
        self.assertIs(False, self.g1.is_finished)
        # Flag the game as finished in 1905
        CentreCount.objects.create(game=self.g1, year=1905, power=self.austria, count=0)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.england, count=0)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.france, count=10)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.germany, count=6)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.italy, count=18)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.russia, count=0)
        CentreCount.objects.create(game=self.g1, year=1905, power=self.turkey, count=0)
        self.g1.is_finished = True
        self.g1.save(update_fields=['is_finished'])
        self.assertEqual(_graph_end_year(self.g1), 1905)
        # Cleanup
        self.g1.centrecount_set.filter(year=1905).delete()
        self.g1.is_finished = False
        self.g1.save(update_fields=['is_finished'])

    def test_graph_end_year_fixed_end(self):
        self.assertIsNone(self.g1.the_round.final_year)
        # Flag the Round as having a fixed game endpoint
        self.g1.the_round.final_year = 1905
        self.g1.the_round.save(update_fields=['final_year'])
        self.assertEqual(_graph_end_year(self.g1), 1905)
        # Cleanup
        self.g1.the_round.final_year = None
        self.g1.the_round.save(update_fields=['final_year'])

    def test_graph_end_year_long_game(self):
        self.assertEqual(self.g1.centrecount_set.filter(year=1915).count(), 0)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.austria, count=0)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.england, count=0)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.france, count=11)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.germany, count=6)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.italy, count=17)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.russia, count=0)
        CentreCount.objects.create(game=self.g1, year=1915, power=self.turkey, count=0)
        self.assertEqual(_graph_end_year(self.g1), 1915)
        # Cleanup
        self.g1.centrecount_set.filter(year=1915).delete()

    def test_sc_graph(self):
        """Test the page that holds the graph image"""
        response = self.client.get(reverse('game_sc_graph',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')

    def test_sc_graph_refresh(self):
        """Test the page that holds the graph image"""
        response = self.client.get(reverse('game_sc_graph_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')

    def test_sc_graph_refresh_after_end(self):
        """Test the page that holds the graph image"""
        self.assertIs(False, self.g1.is_finished)
        self.g1.is_finished = True
        self.g1.save()
        # Game.result_str() needs GamePlayers
        p1 = Player.objects.create(first_name='Andrew', last_name='Aardvark')
        p2 = Player.objects.create(first_name='Bethany', last_name='Bellweather')
        p3 = Player.objects.create(first_name='Charles', last_name='Cockerspaniel')
        p4 = Player.objects.create(first_name='Dorothy', last_name='Dirigible')
        p5 = Player.objects.create(first_name='Edward', last_name='Eggplant')
        p6 = Player.objects.create(first_name='Florence', last_name='Florist')
        p7 = Player.objects.create(first_name='Graham', last_name='Gorgonzola')
        GamePlayer.objects.create(player=p1, game=self.g1, power=self.turkey, score=7)
        GamePlayer.objects.create(player=p2, game=self.g1, power=self.england, score=2)
        GamePlayer.objects.create(player=p3, game=self.g1, power=self.russia, score=6)
        GamePlayer.objects.create(player=p4, game=self.g1, power=self.germany, score=4)
        GamePlayer.objects.create(player=p5, game=self.g1, power=self.austria, score=1)
        GamePlayer.objects.create(player=p6, game=self.g1, power=self.france, score=3)
        GamePlayer.objects.create(player=p7, game=self.g1, power=self.italy, score=5)
        response = self.client.get(reverse('game_sc_graph_refresh',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<meta http-equiv="refresh"')
        self.assertTemplateUsed(response, 'games/sc_graph.html')
        # Clean up
        for p in [p1, p2, p3, p4, p5, p6, p7]:
            p.delete()
        self.g1.is_finished = False
        self.g1.save()

    def test_graph(self):
        """This is the actual graph image"""
        response = self.client.get(reverse('graph_img_scs',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        # Does the response look like a PNG image?
        self.assertEqual(b'\x89PNG\r\n\x1a\n', response.content[:8])

    def test_graph_sparse_data(self):
        """Check that we can generate a graph when some years have missing SC CentreCounts"""
        # Add two elimination years
        sc1 = CentreCount.objects.create(game=self.g1,
                                         year=1902,
                                         power=self.italy,
                                         count=0)
        sc2 = CentreCount.objects.create(game=self.g1,
                                         year=1904,
                                         power=self.austria,
                                         count=0)
        response = self.client.get(reverse('graph_img_scs',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        # Does the response look like a PNG image?
        self.assertEqual(b'\x89PNG\r\n\x1a\n', response.content[:8])
        # Cleanup
        sc1.delete()
        sc2.delete()

    # TODO check initial value for year and season in draw vote page with and without game images

    # TODO check errors from DrawProposal.clean() get displayed
    # - Second passed DrawProposal for one game
    # - Passed DrawProposal with SC counts afterwards
    # - Dead power in non-DIAS DP

    # TODO what about a DrawProposal for a game that was won outright?

    def test_views(self):
        self.assertGreater(self.g1.gameimage_set.count(), 0)
        # Add ownership data so the Supply Centre Ownership link is shown
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1903).count(), 0)
        for sc, p in self.default_owners.items():
            SupplyCentreOwnership.objects.create(game=self.g1,
                                                 sc=SupplyCentre.objects.get(name=sc),
                                                 owner=p,
                                                 year=1903)
        # Add a second image so Latest Position/Position Timelapse links are shown
        first_image = self.g1.gameimage_set.order_by('year', '-season', 'phase').first()
        image = self.g1.gameimage_set.create(year=first_image.year + 1,
                                             season=first_image.season,
                                             phase=first_image.phase,
                                             image=first_image.image.name)
        response = self.client.get(reverse('game_views',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Supply Centre Ownership')
        self.assertContains(response, 'Latest Position')
        self.assertContains(response, 'Position Timelapse')
        self.assertTemplateUsed(response, 'games/view.html')
        # Clean up
        image.delete()
        self.g1.supplycentreownership_set.filter(year=1903).delete()

    def test_overview(self):
        response = self.client.get(reverse('game_overview',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_count.html')

    def test_overview2(self):
        response = self.client.get(reverse('game_overview_2',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_owners.html')

    def test_overview3(self):
        response = self.client.get(reverse('game_overview_3',
                                           args=(self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')

    def test_scrape_external_not_logged_in(self):
        response = self.client.post(reverse('scrape_external_site',
                                            args=(self.t1.pk, self.g1.name)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_scrape_external_get(self):
        """GET must not import anything"""
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.backstabbr_game') as mock_bg:
            response = self.client.get(reverse('scrape_external_site',
                                               args=(self.t1.pk, self.g1.name)),
                                       secure=True)
        self.assertEqual(response.status_code, 405)
        mock_bg.assert_not_called()
        # Cleanup
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])

    def test_scrape_external_no_url(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        self.assertEqual(len(self.g1.external_url), 0)
        response = self.client.post(reverse('scrape_external_site',
                                            args=(self.t1.pk, self.g1.name)),
                                    secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The URL is not for a supported external site.')
        self.assertContains(response, 'No URL was provided.')
        self.assertContains(response, reverse('change_game',
                              args=(self.t1.pk, self.g1.name)))

    @tag('backstabbr')
    def test_scrape_backstabbr_success(self):
        self.assertEqual(len(self.g1.external_url), 0)
        self.assertEqual(self.g1.centrecount_set.count(), 7)
        # Give g1 a backstabbr URL
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('scrape_external_site',
                                            args=(self.t1.pk, self.g1.name)),
                                    secure=True)
        # TODO Check the information displayed on the page
        self.assertContains(response, '1912')
        self.assertTemplateUsed(response, 'games/scrape_external_site.html')
        # We should have added CentreCounts and SupplyCentreOwnerships for 1912
        ccs = self.g1.centrecount_set.filter(year=1912)
        self.assertEqual(len(ccs), 7)
        scos = self.g1.supplycentreownership_set.filter(year=1912)
        self.assertEqual(len(scos), 34)
        scrape_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == ADDITION
                    and {'form': {'name': 'Backstabbr import'}} in json.loads(entry.change_message)
                    for entry in scrape_entries))
        # Clean up
        self.g1.external_url = ''
        ccs.delete()
        scos.delete()
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    @tag('webdip')
    def test_scrape_webdip_success(self):
        self.assertEqual(len(self.g1.external_url), 0)
        self.assertEqual(self.g1.centrecount_set.count(), 7)
        self.assertIs(False, self.g1.is_finished)
        # Give g1 a webdip URL
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('scrape_external_site',
                                            args=(self.t1.pk, self.g1.name)),
                                    secure=True)
        # TODO Check the information displayed on the page
        self.assertContains(response, '1911')
        # We should have added CentreCounts for 1911
        ccs = self.g1.centrecount_set.filter(year=1911)
        self.assertEqual(len(ccs), 7)
        # This WebDip game is finished, so local game should be marked finished
        self.g1.refresh_from_db()
        self.assertIs(True, self.g1.is_finished)
        scrape_entries = LogEntry.objects.filter(user__username=self.USERNAME1)
        self.assertTrue(any(entry.action_flag == CHANGE
                    and {'changed': {'fields': ['Is finished']}} in json.loads(entry.change_message)
                    for entry in scrape_entries))
        self.assertTrue(any({'form': {'name': 'WebDiplomacy import'}} in json.loads(entry.change_message)
                    for entry in scrape_entries))
        # Clean up
        self.g1.external_url = ''
        self.g1.is_finished = False
        ccs.delete()
        self.g1.save(update_fields=['external_url', 'is_finished'])
        self.g1.refresh_from_db()

    def test_scrape_webdip_not_accessible(self):
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.webdiplomacy_game', side_effect=webdip.WebDipNotAccessible):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'WebDiplomacy could not be accessed.')
        self.assertContains(response, VALID_WD_URL)
        # Cleanup
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_backstabbr_not_accessible(self):
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.backstabbr_game', side_effect=backstabbr.BackstabbrNotAccessible):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Backstabbr could not be accessed.')
        self.assertContains(response, VALID_BS_URL)
        # Cleanup
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_backstabbr_invalid_url(self):
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.backstabbr_game', side_effect=backstabbr.InvalidGameUrl):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The Backstabbr URL is invalid.')
        self.assertContains(response, VALID_BS_URL)
        # Cleanup
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_webdip_invalid_url(self):
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.webdiplomacy_game', side_effect=webdip.InvalidGameUrl):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The WebDiplomacy URL is invalid.')
        self.assertContains(response, VALID_WD_URL)
        # Cleanup
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_backstabbr_parse_error(self):
        self.g1.external_url = VALID_BS_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.backstabbr_game',
               side_effect=backstabbr.FailedToParse):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The Backstabbr game page could not be parsed.')
        self.assertContains(response, VALID_BS_URL)
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_webdip_parse_error(self):
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.webdiplomacy_game',
               side_effect=webdip.FailedToParse):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The WebDiplomacy game page could not be parsed.')
        self.assertContains(response, VALID_WD_URL)
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_scrape_webdip_unsupported_variant(self):
        self.g1.external_url = VALID_WD_URL
        self.g1.save(update_fields=['external_url'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with patch('tournament.models.Game.webdiplomacy_game',
                   side_effect=webdip.UnsupportedVariant):
            response = self.client.post(reverse('scrape_external_site',
                                                args=(self.t1.pk, self.g1.name)),
                                        secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'The WebDiplomacy game uses an unsupported variant.')
        self.assertContains(response, VALID_WD_URL)
        self.g1.external_url = ''
        self.g1.save(update_fields=['external_url'])
        self.g1.refresh_from_db()

    def test_data_entry_needs_powers(self):
        """Data entry pages redirect to the game page until every player has a power"""
        g = Game.objects.create(name='NoPowers',
                                started_at=self.r1.start,
                                the_round=self.r1,
                                the_set=GameSet.objects.first())
        GamePlayer.objects.create(player=Player.objects.create(first_name='Ann', last_name='Assigned'),
                                  game=g,
                                  power=self.austria)
        GamePlayer.objects.create(player=Player.objects.create(first_name='Uma', last_name='Unassigned'),
                                  game=g)
        self.assertTrue(self.t1.seed_games)
        assign_url = reverse('seed_games', args=(self.t1.pk, self.r1.number()))
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        for url_name, method in [('enter_scs', 'get'),
                                 ('enter_sc_owners', 'get'),
                                 ('draw_vote', 'get'),
                                 ('concession', 'get'),
                                 ('scrape_external_site', 'post')]:
            with self.subTest(url_name=url_name):
                response = getattr(self.client, method)(reverse(url_name, args=(self.t1.pk, g.name)),
                                                        secure=True,
                                                        follow=True)
                self.assertEqual(response.redirect_chain[0], (g.get_absolute_url(), 302))
                self.assertContains(response, 'Powers must be assigned to every player', count=1)
                self.assertContains(response, f'<a href="{assign_url}">assign them here</a>')
        # Without seeding, the link is to the page to modify the game
        self.t1.seed_games = False
        self.t1.save(update_fields=['seed_games'])
        response = self.client.get(reverse('enter_scs', args=(self.t1.pk, g.name)),
                                   secure=True,
                                   follow=True)
        self.assertContains(response,
                            f'<a href="{reverse("change_game", args=(self.t1.pk, g.name))}">assign them here</a>')
        # Clean up
        self.t1.seed_games = True
        self.t1.save(update_fields=['seed_games'])
        g.delete()

    def test_api(self):
        self.assertEqual(self.g1.supplycentreownership_set.filter(year=1903).count(), 0)
        self.assertEqual(self.g1.centrecount_set.filter(year=1903).count(), 0)
        for sc, p in self.default_owners.items():
            SupplyCentreOwnership.objects.create(game=self.g1,
                                                 sc=SupplyCentre.objects.get(name=sc),
                                                 owner=p,
                                                 year=1903)
        self.g1.create_or_update_sc_counts_from_ownerships(1903)
        response = self.client.get(reverse('api_game', args=(1, self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        # Cleanup
        self.g1.supplycentreownership_set.filter(year=1903).delete()
        self.g1.centrecount_set.filter(year=1903).delete()

    def test_api_with_counts_but_no_ownerships(self):
        year = 1903
        self.assertFalse(self.g1.supplycentreownership_set.filter(year=year).exists())
        CentreCount.objects.create(game=self.g1,
                                   power=self.austria,
                                   year=year,
                                   count=5)
        response = self.client.get(reverse('api_game', args=(1, self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn(str(year), data['sc_chart'])
        self.assertNotIn(str(year), data['sc_owners'])
        self.g1.centrecount_set.filter(year=year).delete()

    def test_api_with_passed_draw(self):
        self.assertEqual(self.g1.drawproposal_set.count(), 0)
        dp = DrawProposal.objects.create(game=self.g1,
                                         year=1901,
                                         season=Seasons.SPRING,
                                         passed=True,
                                         proposer=self.austria)
        dp.drawing_powers.add(self.austria)
        dp.drawing_powers.add(self.england)

        response = self.client.get(reverse('api_game', args=(1, self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'application/json')
        data = response.json()
        self.assertIn('draw', data)
        self.assertIsNotNone(data['draw'])
        self.assertEqual(data['draw']['season'], dp.get_season_display())
        self.assertEqual(data['draw']['year'], dp.year)
        self.assertEqual(set(data['draw']['powers']),
                         {str(self.austria), str(self.england)})

        # Cleanup
        self.g1.drawproposal_set.all().delete()

    def test_api_invalid_version(self):
        response = self.client.get(reverse('api_game', args=(7, self.t1.pk, self.g1.name)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)
