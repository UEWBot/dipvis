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
import requests
from urllib.parse import urlencode
from unittest.mock import PropertyMock, patch

from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from tournament.diplomacy import GameSet, GreatPower
from tournament.game_scoring import G_SCORING_SYSTEMS
from tournament.models import (NO_SCORING_SYSTEM_STR, R_SCORING_SYSTEMS,
                               DrawSecrecy, Formats, Game, GamePlayer, Pool,
                               PowerAssignMethods, Round, RoundPlayer,
                               ScoringVisibility, SeederBias, Team, Tournament,
                               TournamentPlayer)
from tournament.players import Player
from tournament.round_views import (_generate_game_name,
                                    _group_seeded_games,
                                    _claim_seed_generation,
                                    _send_board_call_to_discord)


class RoundViewTests(TestCase):
    fixtures = ['game_sets.json']

    def test_generate_game_name_uses_single_board_pool_name(self):
        pool = Pool(name='Beginners Board', slug='beginner-board', board_count=1)
        self.assertEqual(_generate_game_name(2, pool, 1), 'beginner-board-R2')

    def test_generate_game_name_truncates_single_board_pool_name(self):
        pool = Pool(name='Beginners Board',
                    slug='a-pool-name-that-is-far-too-long',
                    board_count=1)
        name = _generate_game_name(12, pool, 1)
        self.assertEqual(name, 'a-pool-name-that-R12')
        self.assertLessEqual(len(name), Game.MAX_NAME_LENGTH)

    def test_generate_game_name_skips_occupied_suffix(self):
        pool = Pool(slug='gold', board_count=1)
        used = {'gold-R2', 'gold-R2-2'}
        self.assertEqual(_generate_game_name(2, pool, 1, used), 'gold-R2-3')

    def test_generate_game_name_skips_occupied_suffix_without_pool(self):
        used = {'R2GA', 'R2GA-2'}
        self.assertEqual(_generate_game_name(2, None, 1, used), 'R2GA-3')

    def test_group_seeded_games_keeps_multiple_doublers_adjacent(self):
        tournament_players = list(self.t1.tournamentplayer_set.all()[:4])
        game_one = (None,
                    {(tournament_players[0], None),
                     (tournament_players[1], None)},
                    [])
        game_two = (None,
                    {(tournament_players[2], None),
                     (tournament_players[3], None)},
                    [])
        game_three = (None,
                      {(tournament_players[0], None),
                       (tournament_players[2], None)},
                      [])

        ordered_games = _group_seeded_games([game_one, game_two, game_three])

        self.assertEqual(ordered_games, [game_one, game_three, game_two])

    def test_claim_seed_generation_rejects_stale_generation(self):
        generation = self.r11.seed_generation

        self.assertTrue(_claim_seed_generation(self.r11, generation))
        self.r11.refresh_from_db()
        self.assertEqual(self.r11.seed_generation, generation + 1)
        self.assertFalse(_claim_seed_generation(self.r11, generation))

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

        cls.gibsons = GameSet.objects.get(name='Gibsons')
        cls.ah = GameSet.objects.get(name='Avalon Hill')

        # A superuser
        cls.USERNAME1 = 'superuser'
        cls.PWORD1 = 'l33tPw0rd'
        u1 = User.objects.create_user(username=cls.USERNAME1,
                                      password=cls.PWORD1,
                                      is_superuser=True)
        u1.save()

        # Some Players
        cls.p1 = Player.objects.create(first_name='Angela',
                                       last_name='Ampersand')
        cls.p2 = Player.objects.create(first_name='Bobby',
                                       last_name='Bandersnatch')
        cls.p3 = Player.objects.create(first_name='Cassandra',
                                       last_name='Cucumber')
        cls.p4 = Player.objects.create(first_name='Derek',
                                       last_name='Dromedary')
        cls.p5 = Player.objects.create(first_name='Ethel',
                                       last_name='Elephant')
        cls.p6 = Player.objects.create(first_name='Frank',
                                       last_name='Frankfurter')
        cls.p7 = Player.objects.create(first_name='Georgette',
                                       last_name='Grape')
        cls.p8 = Player.objects.create(first_name='Harry',
                                       last_name='Heffalump')
        cls.p9 = Player.objects.create(first_name='Iris',
                                       last_name='Ignoramus')
        cls.p10 = Player.objects.create(first_name='Jake',
                                        last_name='Jalopy')
        cls.p11 = Player.objects.create(first_name='Katrina',
                                        last_name='Kingpin')
        cls.p12 = Player.objects.create(first_name='Lucas',
                                        last_name='Lemon')
        cls.p13 = Player.objects.create(first_name='Margaret',
                                        last_name='Maleficent')
        cls.p14 = Player.objects.create(first_name='Nigel',
                                        last_name='Notorious')

        today = dt.date.today()
        # Published Tournament so it's visible to all
        cls.t1 = Tournament.objects.create(name='t1',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           is_published=True,
                                           seed_games=False,
                                           format=Formats.VFTF)
        cls.r11 = Round.objects.create(tournament=cls.t1,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=dt.datetime.combine(cls.t1.start_date,
                                                                 dt.time(hour=8,
                                                                         tzinfo=dt.timezone.utc)))
        # Add TournamentPlayers
        TournamentPlayer.objects.create(player=cls.p1,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p2,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p3,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p4,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p5,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p6,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p7,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p8,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p9,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p10,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p11,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p12,
                                        tournament=cls.t1)
        TournamentPlayer.objects.create(player=cls.p13,
                                        tournament=cls.t1)
        # And RoundPlayers
        cls.rp11 = RoundPlayer.objects.create(player=cls.p1, the_round=cls.r11)
        cls.rp12 = RoundPlayer.objects.create(player=cls.p2, the_round=cls.r11)
        cls.rp13 = RoundPlayer.objects.create(player=cls.p3, the_round=cls.r11)
        cls.rp14 = RoundPlayer.objects.create(player=cls.p4, the_round=cls.r11)
        cls.rp15 = RoundPlayer.objects.create(player=cls.p5, the_round=cls.r11)
        cls.rp16 = RoundPlayer.objects.create(player=cls.p6, the_round=cls.r11)
        cls.rp17 = RoundPlayer.objects.create(player=cls.p7, the_round=cls.r11)
        cls.rp18 = RoundPlayer.objects.create(player=cls.p8, the_round=cls.r11)
        cls.rp19 = RoundPlayer.objects.create(player=cls.p9, the_round=cls.r11)
        cls.rp110 = RoundPlayer.objects.create(player=cls.p10, the_round=cls.r11)
        cls.rp111 = RoundPlayer.objects.create(player=cls.p11, the_round=cls.r11)
        cls.rp112 = RoundPlayer.objects.create(player=cls.p12, the_round=cls.r11, game_count=0)
        cls.rp113 = RoundPlayer.objects.create(player=cls.p13, the_round=cls.r11, game_count=2)

        # Published Tournament so it's visible to all. PREFERENCES power assignment
        cls.t2 = Tournament.objects.create(name='t2',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           power_assignment=PowerAssignMethods.PREFERENCES,
                                           is_published=True)
        cls.r21 = Round.objects.create(tournament=cls.t2,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=dt.datetime.combine(cls.t2.start_date,
                                                                 dt.time(hour=8,
                                                                         tzinfo=dt.timezone.utc)))
        cls.r22 = Round.objects.create(tournament=cls.t2,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=cls.r21.start + dt.timedelta(hours=24))
        cls.r23 = Round.objects.create(tournament=cls.t2,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=cls.r21.start + dt.timedelta(hours=48))
        TournamentPlayer.objects.create(player=cls.p1,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p2,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p3,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p4,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p5,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p6,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p7,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p8,
                                        tournament=cls.t2)
        TournamentPlayer.objects.create(player=cls.p9,
                                        tournament=cls.t2)
        # First Round has no RoundPlayers
        # Second Round has only 6 RoundPlayers
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r22)
        RoundPlayer.objects.create(player=cls.p4, the_round=cls.r22)
        RoundPlayer.objects.create(player=cls.p5, the_round=cls.r22)
        RoundPlayer.objects.create(player=cls.p6, the_round=cls.r22)
        RoundPlayer.objects.create(player=cls.p7, the_round=cls.r22)
        RoundPlayer.objects.create(player=cls.p8, the_round=cls.r22)
        # Third Round has exactly seven RoundPlayers
        cls.rp21 = RoundPlayer.objects.create(player=cls.p1, the_round=cls.r23)
        cls.rp23 = RoundPlayer.objects.create(player=cls.p3, the_round=cls.r23)
        cls.rp24 = RoundPlayer.objects.create(player=cls.p4, the_round=cls.r23)
        cls.rp25 = RoundPlayer.objects.create(player=cls.p5, the_round=cls.r23)
        cls.rp26 = RoundPlayer.objects.create(player=cls.p6, the_round=cls.r23)
        cls.rp27 = RoundPlayer.objects.create(player=cls.p7, the_round=cls.r23)
        cls.rp28 = RoundPlayer.objects.create(player=cls.p8, the_round=cls.r23)

        # Published Tournament so it's visible to all. AUTO power assignment
        cls.t3 = Tournament.objects.create(name='t3',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           power_assignment=PowerAssignMethods.AUTO,
                                           is_published=True,
                                           seed_games=True)
        cls.r31 = Round.objects.create(tournament=cls.t3,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=dt.datetime.combine(cls.t3.start_date,
                                                                 dt.time(hour=8,
                                                                         tzinfo=dt.timezone.utc)))
        cls.r32 = Round.objects.create(tournament=cls.t3,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=cls.r31.start + dt.timedelta(hours=24))
        TournamentPlayer.objects.create(player=cls.p1,
                                        tournament=cls.t3)
        cls.tp2 = TournamentPlayer.objects.create(player=cls.p2,
                                                  tournament=cls.t3)
        cls.tp3 = TournamentPlayer.objects.create(player=cls.p3,
                                                  tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p4,
                                        tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p5,
                                        tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p6,
                                        tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p7,
                                        tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p8,
                                        tournament=cls.t3)
        TournamentPlayer.objects.create(player=cls.p9,
                                        tournament=cls.t3)
        # Add SeederBias for a pair of players
        SeederBias.objects.create(player1=cls.tp2, player2=cls.tp3)
        # First Round has exactly seven RoundPlayers
        RoundPlayer.objects.create(player=cls.p1, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p4, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p5, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p6, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p7, the_round=cls.r31)
        RoundPlayer.objects.create(player=cls.p8, the_round=cls.r31)
        # Second Round has eight RoundPlayers, one sitting out
        RoundPlayer.objects.create(player=cls.p1, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p4, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p5, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p6, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p7, the_round=cls.r32)
        RoundPlayer.objects.create(player=cls.p8, the_round=cls.r32, game_count=0)
        RoundPlayer.objects.create(player=cls.p9, the_round=cls.r32)
        # Add a single Game to the first Round
        g = Game.objects.create(name='T3R1G1',
                                started_at=cls.r31.start,
                                is_finished=True,
                                the_round=cls.r31,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=cls.p1, game=g, power=cls.turkey)
        GamePlayer.objects.create(player=cls.p3, game=g, power=cls.russia)
        GamePlayer.objects.create(player=cls.p4, game=g, power=cls.italy)
        GamePlayer.objects.create(player=cls.p5, game=g, power=cls.germany)
        GamePlayer.objects.create(player=cls.p6, game=g, power=cls.france)
        GamePlayer.objects.create(player=cls.p7, game=g, power=cls.england)
        GamePlayer.objects.create(player=cls.p8, game=g, power=cls.austria)
        cls.r31.set_is_finished()

        # Published Tournament so it's visible to all. AUTO power assignment
        cls.t4 = Tournament.objects.create(name='t4',
                                           start_date=today,
                                           end_date=today + dt.timedelta(hours=24),
                                           round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                           tournament_scoring_system='Sum all round scores',
                                           draw_secrecy=DrawSecrecy.SECRET,
                                           power_assignment=PowerAssignMethods.AUTO,
                                           is_published=True,
                                           seed_games=True)
        cls.r41 = Round.objects.create(tournament=cls.t4,
                                       scoring_system=G_SCORING_SYSTEMS[0].name,
                                       dias=True,
                                       start=dt.datetime.combine(cls.t4.start_date,
                                                                 dt.time(hour=8,
                                                                         tzinfo=dt.timezone.utc)))
        TournamentPlayer.objects.create(player=cls.p1,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p2,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p3,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p4,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p5,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p6,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p7,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p8,
                                        tournament=cls.t4)
        TournamentPlayer.objects.create(player=cls.p9,
                                        tournament=cls.t4)
        # Round has eight RoundPlayers, 6 playing two games
        RoundPlayer.objects.create(player=cls.p1, the_round=cls.r41)
        RoundPlayer.objects.create(player=cls.p3, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p4, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p5, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p6, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p7, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p8, the_round=cls.r41, game_count=2)
        RoundPlayer.objects.create(player=cls.p9, the_round=cls.r41)
        # Add two finished Games to the Round
        g1 = Game.objects.create(name='T4R1G1',
                                 started_at=cls.r41.start,
                                 is_finished=True,
                                 the_round=cls.r41,
                                 the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=cls.p1, game=g1, power=cls.turkey, score=1)
        GamePlayer.objects.create(player=cls.p3, game=g1, power=cls.russia, score=2)
        GamePlayer.objects.create(player=cls.p4, game=g1, power=cls.italy, score=3)
        GamePlayer.objects.create(player=cls.p5, game=g1, power=cls.germany, score=4)
        GamePlayer.objects.create(player=cls.p6, game=g1, power=cls.france, score=5)
        GamePlayer.objects.create(player=cls.p7, game=g1, power=cls.england, score=6)
        GamePlayer.objects.create(player=cls.p8, game=g1, power=cls.austria, score=7)
        g2 = Game.objects.create(name='T4R1G2',
                                 started_at=cls.r41.start,
                                 is_finished=True,
                                 the_round=cls.r41,
                                 the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=cls.p3, game=g2, power=cls.turkey, score=1)
        GamePlayer.objects.create(player=cls.p4, game=g2, power=cls.russia, score=2)
        GamePlayer.objects.create(player=cls.p5, game=g2, power=cls.italy, score=3)
        GamePlayer.objects.create(player=cls.p6, game=g2, power=cls.germany, score=4)
        GamePlayer.objects.create(player=cls.p7, game=g2, power=cls.france, score=5)
        GamePlayer.objects.create(player=cls.p8, game=g2, power=cls.england, score=6)
        GamePlayer.objects.create(player=cls.p9, game=g2, power=cls.austria, score=7)
        cls.r41.set_is_finished()

    def _set_emails_for_roundplayers(self, roundplayers):
        """Assign deterministic email addresses and restore original values at test cleanup."""
        players = {rp.player for rp in roundplayers}
        original_emails = {player.pk: player.email for player in players}

        def restore_emails():
            for player in players:
                player.refresh_from_db(fields=['email'])
                player.email = original_emails[player.pk]
                player.save(update_fields=['email'])

        self.addCleanup(restore_emails)

        for player in players:
            player.email = f'player{player.pk}@example.com'
            player.save(update_fields=['email'])

    def test_detail(self):
        response = self.client.get(reverse('round_detail',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/detail.html')

    def test_detail_final_year_and_pools(self):
        t = Tournament.objects.create(name='detail_final_year',
                                      start_date=dt.date.today(),
                                      end_date=dt.date.today() + dt.timedelta(hours=24),
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        r = Round.objects.create(tournament=t,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=False,
                                 start=dt.datetime.combine(t.start_date,
                                                           dt.time(hour=8,
                                                                   tzinfo=dt.timezone.utc)),
                                 final_year=1905)
        Pool.objects.create(the_round=r,
                            name='Pool A',
                            board_count=2)

        response = self.client.get(reverse('round_detail', args=(t.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/detail.html')
        self.assertContains(response, 'Games in this round end with 1905.')
        self.assertContains(response, 'Pools:')
        self.assertContains(response, 'Pool A')
        self.assertContains(response, '2 games')
        # Clean up
        t.delete()

    def test_detail_earliest_end_time_and_games(self):
        t = Tournament.objects.create(name='detail_earliest_end_time',
                                      start_date=dt.date.today(),
                                      end_date=dt.date.today() + dt.timedelta(hours=24),
                                      round_scoring_system=R_SCORING_SYSTEMS[0].name,
                                      tournament_scoring_system='Sum all round scores',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        r = Round.objects.create(tournament=t,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=False,
                                 start=dt.datetime.combine(t.start_date,
                                                           dt.time(hour=8,
                                                                   tzinfo=dt.timezone.utc)),
                                 earliest_end_time=dt.datetime.combine(t.start_date,
                                                                       dt.time(hour=10,
                                                                               tzinfo=dt.timezone.utc)),
                                 latest_end_time=dt.datetime.combine(t.start_date,
                                                                     dt.time(hour=12,
                                                                             tzinfo=dt.timezone.utc)))
        g = Game.objects.create(name='detail-round-game',
                                started_at=r.start,
                                is_finished=True,
                                the_round=r,
                                the_set=self.ah)

        response = self.client.get(reverse('round_detail', args=(t.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/detail.html')
        self.assertContains(response, 'Games in this round will end between')
        self.assertContains(response, 'detail-round-game')
        self.assertContains(response, ' (Complete)')
        # Clean up
        t.delete()

    def test_detail_seed_games_warning_and_pooled_games(self):
        r = self.r31
        g = r.game_set.first()
        pool = Pool.objects.create(the_round=r,
                                   name='Pool B',
                                   board_count=1)
        g.pool = pool
        g.save(update_fields=['pool'])

        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('round_detail', args=(self.t3.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/detail.html')
        self.assertContains(response, 'Pool B:')
        self.assertContains(response, 'T3R1G1')
        self.assertContains(response, ' (Complete)')
        self.assertContains(response, 'permanently delete the existing 1 games!')
        self.assertContains(response, f'action="{reverse("create_seeded_games", args=(self.t3.pk, 1))}"')
        # Clean up
        g.pool = None
        g.save(update_fields=['pool'])
        pool.delete()

    def test_detail_non_existent_round(self):
        response = self.client.get(reverse('round_detail',
                                           args=(self.t1.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_detail_seed_games_permission(self):
        u = User.objects.create_user(username='game_adder', password='pw')
        url = reverse('round_detail', args=(self.t3.pk, 1))
        seed_url = reverse('create_seeded_games', args=(self.t3.pk, 1))
        self.client.login(username='game_adder', password='pw')
        response = self.client.get(url, secure=True)
        self.assertNotContains(response, seed_url)
        u.user_permissions.add(Permission.objects.get(codename='add_game'))
        response = self.client.get(url, secure=True)
        self.assertContains(response, seed_url)

    def test_detail_scores_hidden(self):
        with patch.object(Tournament, 'scores_are_public', new_callable=PropertyMock, return_value=False):
            response = self.client.get(reverse('round_detail', args=(self.t1.pk, 1)),
                                       secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Scoring system:')
        self.assertNotContains(response, reverse('round_scores', args=(self.t1.pk, 1)))

    def test_round_scores_scores_hidden(self):
        with patch.object(Tournament, 'scores_are_public', new_callable=PropertyMock, return_value=False):
            response = self.client.get(reverse('round_scores', args=(self.t2.pk, 2)),
                                       secure=True)
        self.assertEqual(response.status_code, 404)

    def test_board_call_csv(self):
        response = self.client.get(reverse('board_call_csv',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)

    def test_board_call_csv_no_powers(self):
        r = self.t4.round_numbered(1)
        g = r.game_set.first()
        powers = {}
        for gp in g.gameplayer_set.all():
            powers[gp] = gp.power
            gp.power = None
            gp.save(update_fields=['power'])
        response = self.client.get(reverse('board_call_csv',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        # Clean up
        for gp, power in powers.items():
            gp.power = power
            gp.save(update_fields=['power'])

    def test_round_scores(self):
        self.assertEqual(ScoringVisibility.CURRENT, self.t2.scoring_visibility)
        response = self.client.get(reverse('round_scores',
                                           args=(self.t2.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/scores.html')

    def test_round_scores_no_round_scores_template_non_final_scores(self):
        t = Tournament.objects.create(name='round_scores_no_round_scores',
                                      start_date=dt.date.today(),
                                      end_date=dt.date.today() + dt.timedelta(hours=24),
                                      round_scoring_system=NO_SCORING_SYSTEM_STR,
                                      tournament_scoring_system='Sum best 3 games in any rounds',
                                      draw_secrecy=DrawSecrecy.SECRET,
                                      is_published=True)
        r1 = Round.objects.create(tournament=t,
                                  scoring_system=G_SCORING_SYSTEMS[0].name,
                                  dias=True,
                                  start=dt.datetime.combine(t.start_date,
                                                            dt.time(hour=8,
                                                                    tzinfo=dt.timezone.utc)))
        r2 = Round.objects.create(tournament=t,
                                  scoring_system=G_SCORING_SYSTEMS[0].name,
                                  dias=True,
                                  start=r1.start + dt.timedelta(hours=24))
        TournamentPlayer.objects.create(player=self.p1,
                                        tournament=t)
        RoundPlayer.objects.create(player=self.p1,
                                   the_round=r1)
        RoundPlayer.objects.create(player=self.p1,
                                   the_round=r2,
                                   score=1.23)
        g = Game.objects.create(name='round_scores_game',
                                started_at=r1.start,
                                is_finished=False,
                                the_round=r1,
                                the_set=self.ah)
        GamePlayer.objects.create(player=self.p1,
                                  game=g,
                                  power=self.turkey,
                                  score=4.56)

        response = self.client.get(reverse('round_scores', args=(t.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '4.56')
        self.assertContains(response, '1.23*')
        self.assertTemplateUsed(response, 'rounds/scores_no_round_scores.html')

        # Cleanup
        t.delete()

    def test_round_scores_large_round_number(self):
        """Beyond last round is allowed"""
        self.assertEqual(ScoringVisibility.CURRENT, self.t2.scoring_visibility)
        self.assertTrue(self.t2.tournament_scoring_system_obj().uses_round_scores)
        tss = self.t2.tournament_scoring_system
        self.t2.tournament_scoring_system = "Best single game result"
        self.t2.save()
        response = self.client.get(reverse('round_scores',
                                           args=(self.t2.pk, 10)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/scores_no_round_scores.html')
        # Cleanup
        self.t2.tournament_scoring_system = tss
        self.t2.save()

    def test_round_scores_no_scores_shown(self):
        """Scores kept secret until the round has ended"""
        self.assertEqual(ScoringVisibility.CURRENT, self.t2.scoring_visibility)
        self.assertFalse(self.t2.round_set.filter(is_finished=True).exists())
        self.t2.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t2.save()
        response = self.client.get(reverse('round_scores',
                                           args=(self.t2.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/scores.html')
        # Cleanup
        self.t2.scoring_visibility = ScoringVisibility.CURRENT
        self.t2.save()

    def test_round_scores_some_scores_shown(self):
        """Scores kept secret until the round has ended, then shown"""
        self.assertEqual(ScoringVisibility.CURRENT, self.t2.scoring_visibility)
        r1 = self.t2.round_numbered(1)
        self.assertFalse(r1.is_finished)
        self.assertFalse(self.t2.round_numbered(2).is_finished)
        self.t2.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t2.save()
        r1.is_finished = True
        r1.save()
        response = self.client.get(reverse('round_scores',
                                           args=(self.t2.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/scores.html')
        # Cleanup
        r1.is_finished = False
        r1.save()
        self.t2.scoring_visibility = ScoringVisibility.CURRENT
        self.t2.save()

    def test_round_scores_all_scores_shown(self):
        """Scores shown if the round has ended"""
        self.assertEqual(ScoringVisibility.CURRENT, self.t2.scoring_visibility)
        r1 = self.t2.round_numbered(1)
        self.assertFalse(r1.is_finished)
        self.t2.scoring_visibility = ScoringVisibility.LAST_ROUND
        self.t2.save()
        r1.is_finished = True
        r1.save()
        response = self.client.get(reverse('round_scores',
                                           args=(self.t2.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/scores.html')
        # Cleanup
        r1.is_finished = False
        r1.save()
        self.t2.scoring_visibility = ScoringVisibility.CURRENT
        self.t2.save()

    def test_game_cycle_no_games(self):
        response = self.client.get(reverse('round_sc_graphs',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_game_cycle_one_game(self):
        response = self.client.get(reverse('round_sc_graphs',
                                           args=(self.t3.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')
        # Should redirect to itself
        self.assertContains(response, 'sc_graphs/T3R1G1/')

    def test_game_cycle_two_games(self):
        response = self.client.get(reverse('round_sc_graphs',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')
        # Should redirect to game 2
        self.assertContains(response, 'sc_graphs/T4R1G2/')
        response = self.client.get(reverse('round_sc_graphs_from_game',
                                           args=(self.t4.pk, 1, 'T4R1G2')),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/sc_graph.html')
        # Should redirect back to game 1
        self.assertContains(response, 'sc_graphs/T4R1G1/')

    def test_game_cycle_invalid_game(self):
        response = self.client.get(reverse('round_sc_graphs_from_game',
                                           args=(self.t4.pk, 1, 'T4R1G3')),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_roll_call_not_logged_in(self):
        response = self.client.get(reverse('round_roll_call',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_roll_call_one_round(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('round_roll_call',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/roll_call.html')
        self.assertContains(response, 'id="select-all-present"')
        self.assertContains(response, 'name$="-present"')
        # The page's styles should be in the <head>
        head = response.content.decode().split('</head>')[0]
        self.assertIn('.readonly-look:disabled', head)
        self.assertIn('.center-checkbox', head)

    def test_roll_call_get_player_field_rendering(self):
        """Pre-populated rows show player name as text; blank extra rows show a select."""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('round_roll_call',
                                           args=(self.t3.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        # Every t3 round-2 player name should appear as plain text (not inside a select)
        for tp in self.t3.tournamentplayer_set.select_related('player'):
            name = str(tp.player)
            self.assertIn(name, content)
        # The player select widget should only appear for the blank extra rows,
        # not for any pre-populated slot.  A select is identifiable by its id
        # matching id_form-{n}-player. There should be exactly 2 extra selects.
        import re
        selects = re.findall(r'id="id_form-\d+-player"', content)
        self.assertEqual(2, len(selects))
        # The player column should be a row heading, and the other headings column headings
        formset = response.context['formset']
        self.assertEqual(content.count('<th scope="row">'), formset.total_form_count())
        self.assertEqual(content.count('<th scope="col">'), len(formset.forms[0].visible_fields()))

    def test_roll_call_post_current_round_no_seeding(self):
        """roll_call() POST for t1, which only has a single Round"""
        self.assertEqual(self.t1.current_round().number(), 1)
        self.assertIs(False, self.t1.seed_games)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # These are the existing 13 RoundPlayers, plus one new one and one blank
        data = urlencode({'form-TOTAL_FORMS': '15',
                          'form-INITIAL_FORMS': '13',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-1-player': str(self.p2.pk),
                          'form-1-present': 'ok',
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-4-player': str(self.p5.pk),
                          'form-5-player': str(self.p6.pk),
                          'form-6-player': str(self.p7.pk),
                          'form-7-player': str(self.p8.pk),
                          'form-8-player': str(self.p9.pk),
                          'form-9-player': str(self.p10.pk),
                          'form-10-player': str(self.p11.pk),
                          'form-11-player': str(self.p12.pk),
                          'form-12-player': str(self.p13.pk),
                          'form-13-player': str(self.p14.pk),
                          'form-13-present': 'ok',
                          'form-14-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the create games page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('create_games', args=(self.t1.pk, 1)))
        # Check that TournamentPlayers and RoundPlayers were created and deleted correctly
        tp_qs = TournamentPlayer.objects.filter(player=self.p14)
        self.assertTrue(tp_qs.exists())
        self.assertEqual(self.r11.roundplayer_set.count(), 3)
        for rp in self.r11.roundplayer_set.all():
            self.assertIn(rp.player, [self.p2, self.p3, self.p14])
        # Clean up
        tp_qs.delete()
        self.r11.roundplayer_set.filter(player=self.p14).delete()
        self.rp11 = RoundPlayer.objects.create(player=self.p1, the_round=self.r11)
        self.rp14 = RoundPlayer.objects.create(player=self.p4, the_round=self.r11)
        self.rp15 = RoundPlayer.objects.create(player=self.p5, the_round=self.r11)
        self.rp16 = RoundPlayer.objects.create(player=self.p6, the_round=self.r11)
        self.rp17 = RoundPlayer.objects.create(player=self.p7, the_round=self.r11)
        self.rp18 = RoundPlayer.objects.create(player=self.p8, the_round=self.r11)
        self.rp19 = RoundPlayer.objects.create(player=self.p9, the_round=self.r11)
        self.rp110 = RoundPlayer.objects.create(player=self.p10, the_round=self.r11)
        self.rp111 = RoundPlayer.objects.create(player=self.p11, the_round=self.r11)
        self.rp112 = RoundPlayer.objects.create(player=self.p12, the_round=self.r11, game_count=0)
        self.rp113 = RoundPlayer.objects.create(player=self.p13, the_round=self.r11, game_count=2)

    @patch('tournament.models.send_prefs_email', return_value=(1, 1))
    def test_roll_call_post_prefs_email_fails(self, mock_send):
        """roll_call() POST adding a new TournamentPlayer whose preferences email fails"""
        self.assertFalse(TournamentPlayer.objects.filter(player=self.p14, tournament=self.t1).exists())
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'form-TOTAL_FORMS': '15',
                          'form-INITIAL_FORMS': '13',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-8-present': 'ok',
                          'form-9-player': str(self.p10.pk),
                          'form-9-present': 'ok',
                          'form-10-player': str(self.p11.pk),
                          'form-10-present': 'ok',
                          'form-11-player': str(self.p12.pk),
                          'form-11-present': 'ok',
                          'form-12-player': str(self.p13.pk),
                          'form-12-present': 'ok',
                          'form-13-player': str(self.p14.pk),
                          'form-13-present': 'ok',
                          'form-14-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        mock_send.assert_called_once()
        self.assertEqual([str(m) for m in get_messages(response.wsgi_request)],
                         ['1 of 1 preferences email failed to send.'])

    def test_roll_call_post_current_round_with_seeding(self):
        """roll_call POST for current round of a tournament with seeding"""
        self.assertEqual(self.t3.current_round().number(), 2)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # INITIAL_FORMS matches the number of tournament players the view puts in
        # the initial list (all 9, ordered by last_name/first_name). p2 is not a
        # RoundPlayer for this round so is submitted as not-present.
        # Forms 9-10 are blank extra rows (omitting present key = unchecked).
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-8-present': 'ok',
                          'form-9-player': '',
                          'form-10-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the get seven page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('get_seven', args=(self.t3.pk, 2)))
        # No clean up needed because we left the same 8 players playing

    def test_roll_call_post_current_round_with_pools(self):
        """roll_call POST for current round of a tournament with pools"""
        r = self.t3.current_round()
        self.assertEqual(r.number(), 2)
        Pool.objects.create(the_round=r,
                            name='Fixed',
                            board_count=1)
        Pool.objects.create(the_round=r,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # Same player ordering and blank-row logic as test_roll_call_post_current_round_with_seeding.
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-8-present': 'ok',
                          'form-9-player': '',
                          'form-10-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should redirect to the populate pools page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('populate_pools', args=(self.t3.pk, 2)))
        # No clean up needed because we left the same 8 players playing

    def test_roll_call_post_old_round(self):
        """POST of roll_call() for a Round that is finished"""
        self.assertIs(True, self.t3.round_numbered(1).is_finished)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # This just confirms the actual players.
        # Players not in this round (p2 and p9) are submitted without a present flag.
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-9-player': str(self.p14.pk),
                          'form-10-player': ''})
        url = reverse('round_roll_call', args=(self.t3.pk, 1))
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Should still redirect to the get seven page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('get_seven', args=(self.t3.pk, 1)))
        self.t3.tournamentplayer_set.filter(player=self.p14).delete()

    def test_roll_call_post_old_round_refuse_delete(self):
        """POST of roll_call() for a Round that is finished, trying to delete a player who played a game"""
        r = self.t3.round_numbered(1)
        self.assertIs(True, r.is_finished)
        self.assertTrue(GamePlayer.objects.filter(game__the_round=r, player=self.p3).exists())
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # p3 is submitted as not-present; the view should refuse because p3 played a game.
        # p2 and p9 are not in the round and submitted without a present flag.
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-9-player': '',
                          'form-10-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t3.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertContains(response, ' did play this round')
        self.assertTemplateUsed(response, 'rounds/roll_call.html')
        self.assertTrue(GamePlayer.objects.filter(game__the_round=r, player=self.p3).exists())

    def test_roll_call_post_add_duplicate_player(self):
        """POST of roll_call() where we add a TournamentPlayer who's already playing"""
        self.assertIs(True, self.t3.round_numbered(1).is_finished)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # All 9 tournament players in initial order; p3 also appears in the first
        # blank extra row (form-9) to trigger the duplicate-player error.
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p1.pk),
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-9-player': str(self.p3.pk),
                          'form-9-present': 'ok',
                          'form-10-player': ''})
        url = reverse('round_roll_call', args=(self.t3.pk, 1))
        response = self.client.post(url,
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # There should be a validation error for the last player
        self.assertContains(response, 'appears more than once')
        self.assertTemplateUsed(response, 'rounds/roll_call.html')
        # Should re-load the same page
        self.assertEqual(response.context['post_url'], url)
        # No clean up needed because there was an error

    def test_roll_call_post_tampered_player_ignored(self):
        """A tampered player value in a pre-populated row is ignored; the server
        uses the initial (disabled) player value instead."""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # Submit all 9 tournament players for t3 round 2, but replace p1 (form-0)
        # with p14 in the POST payload.  Because player is disabled for pre-populated
        # rows, p14 must be silently discarded and p1 must remain in the round.
        data = urlencode({'form-TOTAL_FORMS': '11',
                          'form-INITIAL_FORMS': '9',
                          'form-MAX_NUM_FORMS': '1000',
                          'form-MIN_NUM_FORMS': '0',
                          'form-0-player': str(self.p14.pk),  # tampered - should be ignored
                          'form-0-present': 'ok',
                          'form-1-player': str(self.p2.pk),
                          'form-2-player': str(self.p3.pk),
                          'form-2-present': 'ok',
                          'form-3-player': str(self.p4.pk),
                          'form-3-present': 'ok',
                          'form-4-player': str(self.p5.pk),
                          'form-4-present': 'ok',
                          'form-5-player': str(self.p6.pk),
                          'form-5-present': 'ok',
                          'form-6-player': str(self.p7.pk),
                          'form-6-present': 'ok',
                          'form-7-player': str(self.p8.pk),
                          'form-7-present': 'ok',
                          'form-8-player': str(self.p9.pk),
                          'form-8-present': 'ok',
                          'form-9-player': '',
                          'form-10-player': ''})
        response = self.client.post(reverse('round_roll_call', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Formset accepted (redirect), not a validation error
        self.assertEqual(response.status_code, 302)
        # p1 is still in the round (tamper was ignored)
        self.assertTrue(RoundPlayer.objects.filter(player=self.p1,
                                                    the_round=self.r32).exists())
        # p14 was never added to the round
        self.assertFalse(RoundPlayer.objects.filter(player=self.p14,
                                                     the_round=self.r32).exists())
        # No clean up needed - nothing was modified

    def test_get_seven_not_logged_in(self):
        response = self.client.get(reverse('get_seven',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_get_seven(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('get_seven',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You need <b>either</b>')
        self.assertTemplateUsed(response, 'rounds/get_seven.html')

    def test_get_seven_too_few_players(self):
        """Nothing we can do if have fewer than seven players"""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('get_seven',
                                           args=(self.t2.pk, 2)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_players', args=(self.t2.pk,)))

    def test_get_seven_good_number(self):
        """No action needed if we have an exact multiple of seven players"""
        self.assertEqual(self.t2.round_numbered(3).roundplayer_set.count(), 7)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('get_seven',
                                           args=(self.t2.pk, 3)),
                                   secure=True)
        # We should still get the "get seven" page
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "You don't need anyone to sit out or play two boards.")
        self.assertTemplateUsed(response, 'rounds/get_seven.html')

    def test_get_seven_all_standbys_needed(self):
        """A round with exactly enough standbys should require all of them"""
        r = Round.objects.create(tournament=self.t1,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=True,
                                 start=self.r11.start + dt.timedelta(hours=1))
        for player in [self.p1, self.p2, self.p3, self.p4, self.p5]:
            RoundPlayer.objects.create(player=player, the_round=r)
        RoundPlayer.objects.create(player=self.p6, the_round=r, standby=True)
        RoundPlayer.objects.create(player=self.p7, the_round=r, standby=True)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('get_seven', args=(self.t1.pk, r.number())),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You need all your standby players to play.')
        self.assertTemplateUsed(response, 'rounds/get_seven.html')
        # Clean up
        r.delete()

    def test_get_seven_some_standbys_needed(self):
        """A round with more standbys than needed should only ask for a subset"""
        r = Round.objects.create(tournament=self.t1,
                                 scoring_system=G_SCORING_SYSTEMS[0].name,
                                 dias=True,
                                 start=self.r11.start + dt.timedelta(hours=2))
        for player in [self.p1, self.p2, self.p3, self.p4, self.p5, self.p6]:
            RoundPlayer.objects.create(player=player, the_round=r)
        for player in [self.p7, self.p8, self.p9, self.p10]:
            RoundPlayer.objects.create(player=player, the_round=r, standby=True)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('get_seven', args=(self.t1.pk, r.number())),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'You need one standby player to play,')
        self.assertTemplateUsed(response, 'rounds/get_seven.html')
        # Clean up
        r.delete()

    def test_get_seven_sitters(self):
        """get_seven where we specify people sitting out"""
        # Remember the game_counts
        initial_values = {}
        for rp in self.r11.roundplayer_set.all():
            initial_values[rp] = rp.game_count
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'sitter_0': str(self.rp12.pk),
                          'sitter_1': str(self.rp13.pk),
                          'sitter_2': str(self.rp14.pk),
                          'sitter_3': str(self.rp15.pk),
                          'sitter_4': str(self.rp16.pk),
                          'sitter_5': str(self.rp17.pk)})
        response = self.client.post(reverse('get_seven', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('seed_games', args=(self.t1.pk, 1)))
        # The round should have been seeded
        self.assertTrue(self.r11.game_set.exists())
        # Check that the game_counts have been updated accordingly
        self.rp11.refresh_from_db()
        self.assertEqual(self.rp11.game_count, 1)
        self.rp12.refresh_from_db()
        self.assertEqual(self.rp12.game_count, 0)
        self.rp13.refresh_from_db()
        self.assertEqual(self.rp13.game_count, 0)
        self.rp14.refresh_from_db()
        self.assertEqual(self.rp14.game_count, 0)
        self.rp15.refresh_from_db()
        self.assertEqual(self.rp15.game_count, 0)
        self.rp16.refresh_from_db()
        self.assertEqual(self.rp16.game_count, 0)
        self.rp17.refresh_from_db()
        self.assertEqual(self.rp17.game_count, 0)
        self.rp18.refresh_from_db()
        self.assertEqual(self.rp18.game_count, 1)
        self.rp19.refresh_from_db()
        self.assertEqual(self.rp19.game_count, 1)
        self.rp110.refresh_from_db()
        self.assertEqual(self.rp110.game_count, 1)
        self.rp111.refresh_from_db()
        self.assertEqual(self.rp111.game_count, 1)
        self.rp112.refresh_from_db()
        self.assertEqual(self.rp112.game_count, 1)
        self.rp113.refresh_from_db()
        self.assertEqual(self.rp113.game_count, 1)
        # Clean up
        for rp in self.r11.roundplayer_set.all():
            rp.game_count = initial_values[rp]
            rp.save(update_fields=['game_count'])

    def test_get_seven_doublers(self):
        """get_seven where we specify people playing two games"""
        # Remember the game_counts
        initial_values = {}
        for rp in self.r11.roundplayer_set.all():
            initial_values[rp] = rp.game_count
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'double_0': str(self.rp12.pk)})
        response = self.client.post(reverse('get_seven', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('seed_games', args=(self.t1.pk, 1)))
        # Check that the game_counts have been updated accordingly
        self.rp11.refresh_from_db()
        self.assertEqual(self.rp11.game_count, 1)
        self.rp12.refresh_from_db()
        self.assertEqual(self.rp12.game_count, 2)
        self.rp13.refresh_from_db()
        self.assertEqual(self.rp13.game_count, 1)
        self.rp14.refresh_from_db()
        self.assertEqual(self.rp14.game_count, 1)
        self.rp15.refresh_from_db()
        self.assertEqual(self.rp15.game_count, 1)
        self.rp16.refresh_from_db()
        self.assertEqual(self.rp16.game_count, 1)
        self.rp17.refresh_from_db()
        self.assertEqual(self.rp17.game_count, 1)
        self.rp18.refresh_from_db()
        self.assertEqual(self.rp18.game_count, 1)
        self.rp19.refresh_from_db()
        self.assertEqual(self.rp19.game_count, 1)
        self.rp110.refresh_from_db()
        self.assertEqual(self.rp110.game_count, 1)
        self.rp111.refresh_from_db()
        self.assertEqual(self.rp111.game_count, 1)
        self.rp112.refresh_from_db()
        self.assertEqual(self.rp112.game_count, 1)
        self.rp113.refresh_from_db()
        self.assertEqual(self.rp113.game_count, 1)
        # Clean up
        for rp in self.r11.roundplayer_set.all():
            rp.game_count = initial_values[rp]
            rp.save(update_fields=['game_count'])

    def test_get_seven_standbys(self):
        """Check that we can fill a game with standby players"""
        self.assertEqual(RoundPlayer.objects.filter(the_round=self.r11, standby=True).count(), 0)
        # Set it up so we have 5 players and 8 standbys
        self.rp11.standby = True
        self.rp11.save(update_fields=['standby'])
        self.rp12.standby = True
        self.rp12.save(update_fields=['standby'])
        self.rp14.standby = True
        self.rp14.save(update_fields=['standby'])
        self.rp15.standby = True
        self.rp15.save(update_fields=['standby'])
        self.rp18.standby = True
        self.rp18.save(update_fields=['standby'])
        self.rp110.standby = True
        self.rp110.save(update_fields=['standby'])
        self.rp111.standby = True
        self.rp111.save(update_fields=['standby'])
        self.rp112.standby = True
        self.rp112.save(update_fields=['standby'])
        # Remember the game_counts
        initial_values = {}
        for rp in self.r11.roundplayer_set.all():
            initial_values[rp] = rp.game_count
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'standby_0': str(self.rp12.pk),
                          'standby_1': str(self.rp18.pk),
                          })
        response = self.client.post(reverse('get_seven', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('seed_games', args=(self.t1.pk, 1)))
        # Check that the game_counts have been updated accordingly
        self.rp11.refresh_from_db()
        self.assertEqual(self.rp11.game_count, 0)
        self.rp12.refresh_from_db()
        self.assertEqual(self.rp12.game_count, 1)
        self.rp13.refresh_from_db()
        self.assertEqual(self.rp13.game_count, 1)
        self.rp14.refresh_from_db()
        self.assertEqual(self.rp14.game_count, 0)
        self.rp15.refresh_from_db()
        self.assertEqual(self.rp15.game_count, 0)
        self.rp16.refresh_from_db()
        self.assertEqual(self.rp16.game_count, 1)
        self.rp17.refresh_from_db()
        self.assertEqual(self.rp17.game_count, 1)
        self.rp18.refresh_from_db()
        self.assertEqual(self.rp18.game_count, 1)
        self.rp19.refresh_from_db()
        self.assertEqual(self.rp19.game_count, 1)
        self.rp110.refresh_from_db()
        self.assertEqual(self.rp110.game_count, 0)
        self.rp111.refresh_from_db()
        self.assertEqual(self.rp111.game_count, 0)
        self.rp112.refresh_from_db()
        self.assertEqual(self.rp112.game_count, 0)
        self.rp113.refresh_from_db()
        self.assertEqual(self.rp113.game_count, 1)
        # Clean up
        for rp in self.r11.roundplayer_set.all():
            rp.game_count = initial_values[rp]
            rp.standby = False
            rp.save(update_fields=['standby'])

    def test_get_seven_with_pools_fixed_pool_right(self):
        """get_seven for a round with pools"""
        # Remember the game_counts
        initial_values = {}
        for rp in self.r11.roundplayer_set.all():
            initial_values[rp] = rp.game_count
        pool1 = Pool.objects.create(the_round=self.r11,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=self.r11,
                                    name='Variable')
        # Assign players to pools
        # Correct number in the fixed pool
        for rp in [self.rp11, self.rp12, self.rp13, self.rp14, self.rp15, self.rp16, self.rp17]:
            rp.pool = pool1
            rp.save()
        # Remainder in the variable pool - too few for a game
        for rp in [self.rp18, self.rp19, self.rp110, self.rp111, self.rp112, self.rp113]:
            rp.pool = pool2
            rp.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'double_0': str(self.rp12.pk)})
        response = self.client.post(reverse('get_seven', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('tournament_players', args=(self.t1.pk,)))
        # Clean up
        for rp in self.r11.roundplayer_set.all():
            rp.pool = None
            rp.game_count = initial_values[rp]
            rp.save(update_fields=['game_count'])
        self.r11.pool_set.all().delete()

    def test_get_seven_with_pools_fixed_pool_wrong(self):
        """get_seven for a round with pools"""
        # Remember the game_counts
        initial_values = {}
        for rp in self.r11.roundplayer_set.all():
            initial_values[rp] = rp.game_count
        pool1 = Pool.objects.create(the_round=self.r11,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=self.r11,
                                    name='Variable')
        # Assign players to pools
        # Too few in the fixed pool
        for rp in [self.rp11, self.rp12, self.rp13, self.rp14, self.rp15, self.rp16]:
            rp.pool = pool1
            rp.save()
        # Remainder in the variable pool
        for rp in [self.rp17, self.rp18, self.rp19, self.rp110, self.rp111, self.rp112, self.rp113]:
            rp.pool = pool2
            rp.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = urlencode({'double_0': str(self.rp12.pk)})
        response = self.client.post(reverse('get_seven', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('populate_pools', args=(self.t1.pk, 1)))
        # Clean up
        for rp in self.r11.roundplayer_set.all():
            rp.pool = None
            rp.game_count = initial_values[rp]
            rp.save(update_fields=['game_count'])
        self.r11.pool_set.all().delete()

    def test_populate_pools_not_logged_in(self):
        response = self.client.get(reverse('populate_pools',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_populate_pools_no_pools(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('populate_pools',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 404)

    def test_populate_pools(self):
        Pool.objects.create(the_round=self.r11,
                            name='Fixed',
                            board_count=1)
        Pool.objects.create(the_round=self.r11,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('populate_pools',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/populate_pools.html')
        # Cleanup
        self.r11.pool_set.all().delete()

    def test_populate_too_few_pools(self):
        Pool.objects.create(the_round=self.r11,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with self.assertRaises(Pool.DoesNotExist):
            self.client.get(reverse('populate_pools',
                                    args=(self.t1.pk, 1)),
                            secure=True)
        # Cleanup
        self.r11.pool_set.all().delete()

    def test_populate_too_many_pools(self):
        Pool.objects.create(the_round=self.r11,
                            name='Fixed1',
                            board_count=1)
        Pool.objects.create(the_round=self.r11,
                            name='Fixed2',
                            board_count=1)
        Pool.objects.create(the_round=self.r11,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        with self.assertRaises(Pool.MultipleObjectsReturned):
            self.client.get(reverse('populate_pools',
                                     args=(self.t1.pk, 1)),
                            secure=True)
        # Cleanup
        self.r11.pool_set.all().delete()

    def test_populate_pools_post(self):
        rp13_game_count = self.rp13.game_count
        self.rp13.game_count = 0
        self.rp13.save()
        # Seven players for the fixed pool
        fixed_players = [self.rp12, self.rp13, self.rp16, self.rp17, self.rp19, self.rp110, self.rp113]
        pool1 = Pool.objects.create(the_round=self.r11,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=self.r11,
                                    name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {}
        for n, rp in enumerate(fixed_players, start=1):
            data[f'player_{n}'] = str(rp.pk)
        response = self.client.post(reverse('populate_pools', args=(self.t1.pk, 1)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('get_seven', args=(self.t1.pk, 1)))
        # RoundPlayers should all be assigned to a pool
        # RoundPlayers in the fixed pool should be set to playing one game
        # (they are skipped in the get_seven form)
        for rp in self.r11.roundplayer_set.all():
            if rp in fixed_players:
                self.assertEqual(rp.pool, pool1)
                self.assertEqual(rp.game_count, 1)
            else:
                self.assertEqual(rp.pool, pool2)
        # Cleanup
        self.rp13.game_count = rp13_game_count
        self.rp13.save()
        for rp in self.r11.roundplayer_set.all():
            rp.pool = None
            rp.save()
        self.r11.pool_set.all().delete()

    def test_populate_pools_post_missing_player(self):
        # Seven players for the fixed pool
        fixed_players = [self.rp12, self.rp13, self.rp16, self.rp17, self.rp19, self.rp110, self.rp113]
        Pool.objects.create(the_round=self.r11,
                            name='Fixed',
                            board_count=1)
        Pool.objects.create(the_round=self.r11,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {}
        for n, rp in enumerate(fixed_players, start=1):
            data[f'player_{n}'] = str(rp.pk)
        # Remove one player
        del data['player_4']
        response = self.client.post(reverse('populate_pools', args=(self.t1.pk, 1)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # All 7 players should be required
        self.assertContains(response, 'This field is required.')
        self.assertTemplateUsed(response, 'rounds/populate_pools.html')
        # No RoundPlayers should be assigned to a pool
        for rp in self.r11.roundplayer_set.all():
            self.assertEqual(rp.pool, None)
        # Cleanup
        self.r11.pool_set.all().delete()

    def test_populate_pools_post_duplicate_player(self):
        # Seven players for the fixed pool
        fixed_players = [self.rp12, self.rp13, self.rp16, self.rp12, self.rp19, self.rp110, self.rp113]
        Pool.objects.create(the_round=self.r11,
                            name='Fixed',
                            board_count=1)
        Pool.objects.create(the_round=self.r11,
                            name='Variable')
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        data = {}
        for n, rp in enumerate(fixed_players, start=1):
            data[f'player_{n}'] = str(rp.pk)
        response = self.client.post(reverse('populate_pools', args=(self.t1.pk, 1)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Duplicate should be reported as an error
        self.assertContains(response, 'Player Bobby Bandersnatch appears more than once')
        self.assertTemplateUsed(response, 'rounds/populate_pools.html')
        # No RoundPlayers should be assigned to a pool
        for rp in self.r11.roundplayer_set.all():
            self.assertEqual(rp.pool, None)
        # Cleanup
        self.r11.pool_set.all().delete()

    def test_seed_games_not_logged_in(self):
        response = self.client.get(reverse('seed_games',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_create_seeded_games_not_logged_in(self):
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_seed_games_odd_number(self):
        """if we dont have a mutiple of 7 players, this view should redirect to fix that"""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('get_seven', args=(self.t1.pk, 1)))

    @patch('tournament.round_views._seed_games')
    def test_seed_games_preferences_good_number(self, mock_seed_games):
        """Simple case with exactly seven players with PREFERENCES power assignment"""
        self.assertEqual(self.t2.round_numbered(3).roundplayer_set.count(), 7)
        self.assertEqual(self.t2.round_numbered(3).game_set.count(), 0)
        tps = [self.t2.tournamentplayer_set.get(player=rp.player)
               for rp in self.t2.round_numbered(3).roundplayer_set.all()]
        mock_seed_games.return_value = [(None, {(tp, None) for tp in tps}, [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t2.pk, 3)),
                                    secure=True, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Field labels should be linked to their inputs, with no colon
        self.assertContains(response, '<label for="id_form-0-top_board">Top board</label>', html=True)
        for gp in self.t2.round_numbered(3).game_set.get().gameplayer_set.all():
            label = f'{gp.player}*' if gp.roundplayer().sandboxer else str(gp.player)
            self.assertContains(response, f'<label for="id_form-0-{gp.pk}">{label}</label>', html=True)
        # A single Game should have been created
        g_qs = self.t2.round_numbered(3).game_set
        self.assertEqual(g_qs.count(), 1)
        # with seven GamePlayers
        g = g_qs.get()
        self.assertEqual(g.gameplayer_set.count(), 7)
        # Clean up
        g.delete()

    def _mock_t2r3_seeding(self, mock_seed_games, issues=None):
        tps = [self.t2.tournamentplayer_set.get(player=rp.player)
               for rp in self.t2.round_numbered(3).roundplayer_set.all()]
        mock_seed_games.return_value = [(None, {(tp, None) for tp in tps}, issues or [])]

    def test_create_seeded_games_get(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                                   secure=True)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.t2.round_numbered(3).game_set.count(), 0)

    @patch('tournament.round_views._seed_games')
    def test_seed_games_get_does_not_reseed(self, mock_seed_games):
        self._mock_t2r3_seeding(mock_seed_games)
        r = self.t2.round_numbered(3)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('seed_games', args=(self.t2.pk, 3)))
        g = r.game_set.get()
        r.refresh_from_db()
        generation = r.seed_generation
        for _ in range(2):
            response = self.client.get(reverse('seed_games', args=(self.t2.pk, 3)),
                                       secure=True)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, g.name)
        self.assertEqual(mock_seed_games.call_count, 1)
        self.assertEqual([g.pk], [game.pk for game in r.game_set.all()])
        r.refresh_from_db()
        self.assertEqual(generation, r.seed_generation)
        # Clean up
        g.delete()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_shows_seeding_issues(self, mock_seed_games):
        self._mock_t2r3_seeding(mock_seed_games, issues=['Seeding issue for testing'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                                    secure=True, follow=True)
        self.assertContains(response, 'Seeding issue for testing')
        self.assertContains(response, 'Reseed Games')
        # Clean up
        self.t2.round_numbered(3).game_set.all().delete()

    @patch('tournament.round_views._seed_games')
    def test_create_seeded_games_stale_generation(self, mock_seed_games):
        self._mock_t2r3_seeding(mock_seed_games)
        r = self.t2.round_numbered(3)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                                    {'seed_generation': str(r.seed_generation - 1)},
                                    secure=True)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(r.game_set.count(), 0)
        mock_seed_games.assert_not_called()

    @patch('tournament.round_views._seed_games')
    def test_create_seeded_games_reseed(self, mock_seed_games):
        self._mock_t2r3_seeding(mock_seed_games)
        r = self.t2.round_numbered(3)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                         secure=True)
        first = r.game_set.get()
        r.refresh_from_db()
        response = self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                                    {'seed_generation': str(r.seed_generation)},
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        second = r.game_set.get()
        self.assertNotEqual(first.pk, second.pk)
        # Clean up
        second.delete()

    @patch('tournament.round_views._seed_games')
    def test_create_seeded_games_resets_board_call_sent(self, mock_seed_games):
        """New Games need a new board call"""
        self._mock_t2r3_seeding(mock_seed_games)
        r = self.t2.round_numbered(3)
        r.board_call_sent = True
        r.save(update_fields=['board_call_sent'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        self.client.post(reverse('create_seeded_games', args=(self.t2.pk, 3)),
                         secure=True)
        r.refresh_from_db()
        self.assertFalse(r.board_call_sent)
        # Clean up
        r.game_set.all().delete()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_manual_good_number(self, mock_seed_games):
        """Simple case with exactly seven players with MANUAL power assignment"""
        self.assertEqual(self.t2.round_numbered(3).roundplayer_set.count(), 7)
        self.assertEqual(self.t2.round_numbered(3).game_set.count(), 0)
        self.assertEqual(self.t2.power_assignment, PowerAssignMethods.PREFERENCES)
        self.t2.power_assignment = PowerAssignMethods.MANUAL
        self.t2.save(update_fields=['power_assignment'])
        tps = [self.t2.tournamentplayer_set.get(player=rp.player)
               for rp in self.t2.round_numbered(3).roundplayer_set.all()]
        mock_seed_games.return_value = [(None, {(tp, None) for tp in tps}, [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t2.pk, 3)),
                                    secure=True, follow=True)
        # Check that the powers are not selected in the form (this also checks for status 200)
        self.assertContains(response, 'option value="" selected')
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # A single Game should have been created
        g_qs = self.t2.round_numbered(3).game_set
        self.assertEqual(g_qs.count(), 1)
        # with seven GamePlayers
        g = g_qs.get()
        self.assertEqual(g.gameplayer_set.count(), 7)
        # And no powers assigned
        for gp in g.gameplayer_set.all():
            self.assertIsNone(gp.power)
        # Clean up
        g.delete()
        self.t2.power_assignment = PowerAssignMethods.PREFERENCES
        self.t2.save(update_fields=['power_assignment'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_auto_good_number_with_sitters(self, mock_seed_games):
        """Eight players, one sitting out, AUTO power assignment"""
        self.assertEqual(self.r32.game_set.count(), 0)
        tps = [self.t3.tournamentplayer_set.get(player=rp.player)
               for rp in self.r32.roundplayer_set.all()[:7]]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(None, set(zip(tps, powers)), [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t3.pk, 2)),
                                    secure=True, follow=True)
        # Check that the powers are selected in the form (this also checks for status 200)
        self.assertNotContains(response, 'option value="" selected')
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # A single Game should have been created
        g_qs = self.t3.round_numbered(2).game_set
        self.assertEqual(g_qs.count(), 1)
        # with seven GamePlayers
        g = g_qs.get()
        self.assertEqual(g.gameplayer_set.count(), 7)
        # and powers assigned
        for gp in g.gameplayer_set.all():
            self.assertIsNotNone(gp.power)
        # Clean up
        g.delete()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_auto_good_number_with_doublers(self, mock_seed_games):
        """13 players, one playing two games, AUTO power assignment"""
        self.assertEqual(self.r11.game_set.count(), 0)
        # Tweak initial data for this test
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        tps = [self.t1.tournamentplayer_set.get(player=p)
               for p in [self.p1, self.p2, self.p3, self.p4, self.p5, self.p6, self.p7,
                         self.p8, self.p9, self.p10, self.p11, self.p12, self.p13]]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        game1 = set(zip(tps[:6] + [tps[12]], powers))
        game2 = set(zip(tps[6:], powers))
        mock_seed_games.return_value = [(None, game1, []), (None, game2, [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # Check that the powers are selected in the form (this also checks for status 200)
        self.assertNotContains(response, 'option value="" selected')
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Two Games should have been created
        g_qs = self.t1.round_numbered(1).game_set
        self.assertEqual(g_qs.count(), 2)
        # with seven GamePlayers
        for g in g_qs.all():
            self.assertEqual(g.gameplayer_set.count(), 7)
            # and powers assigned
            for gp in g.gameplayer_set.all():
                self.assertIsNotNone(gp.power)
        # Clean up
        g_qs.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_with_teams(self, mock_seed_games):
        """14 players, AUTO power assignment"""
        self.assertEqual(self.r11.game_set.count(), 0)
        tp = TournamentPlayer.objects.create(player=self.p14,
                                             tournament=self.t1)
        rp = RoundPlayer.objects.create(player=self.p14,
                                        the_round=self.r11)
        self.assertEqual(self.rp112.game_count, 0)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.assertEqual(self.rp113.game_count, 2)
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        # Create two teams
        self.t1.team_size = 2
        self.t1.save(update_fields=['team_size'])
        self.r11.is_team_round = True
        self.r11.save(update_fields=['is_team_round'])
        tm1 = Team.objects.create(tournament=self.t1,
                                  name="Test team 1")
        tm1.players.add(self.p2)
        tm1.players.add(self.p4)
        tm2 = Team.objects.create(tournament=self.t1,
                                  name="Test team 2")
        tm2.players.add(self.p3)
        tm2.players.add(self.p14)

        tps_game1 = [self.t1.tournamentplayer_set.get(player=p)
                     for p in [self.p1, self.p2, self.p3, self.p5, self.p6, self.p7, self.p8]]
        tps_game2 = [self.t1.tournamentplayer_set.get(player=p)
                     for p in [self.p4, self.p9, self.p10, self.p11, self.p12, self.p13, self.p14]]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(None, set(zip(tps_game1, powers)), []),
                                        (None, set(zip(tps_game2, powers)), [])]

        # Tweak initial data for this test
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # Check that the powers are selected in the form (this also checks for status 200)
        self.assertNotContains(response, 'option value="" selected')
        # Two Games should have been created
        g_qs = self.t1.round_numbered(1).game_set
        self.assertEqual(g_qs.count(), 2)
        # with seven GamePlayers
        for g in g_qs.all():
            self.assertEqual(g.gameplayer_set.count(), 7)
            # and powers assigned
            for gp in g.gameplayer_set.all():
                self.assertIsNotNone(gp.power)
        # Team members should not be playing each other
        for tm in [tm1, tm2]:
            games = set()
            gps = tm.gameplayers()
            for gp in gps:
                games.add(gp.game)
            self.assertEqual(len(games), len(gps))
        # Clean up
        tm1.delete()
        tm2.delete()
        g_qs.all().delete()
        rp.delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])
        tp.delete()
        self.r11.is_team_round = False
        self.r11.save(update_fields=['is_team_round'])
        self.t1.team_size = None
        self.t1.save(update_fields=['team_size'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_with_pools(self, mock_seed_games):
        self.assertEqual(self.t1.power_assignment, PowerAssignMethods.AUTO)
        self.t1.power_assignment = PowerAssignMethods.MANUAL
        self.t1.save()
        r = self.t1.round_numbered(1)
        self.assertFalse(r.game_set.exists())
        tp = TournamentPlayer.objects.create(player=self.p14,
                                             tournament=self.t1)
        new_rp = RoundPlayer.objects.create(player=self.p14,
                                            the_round=self.r11)
        self.assertEqual(self.rp112.game_count, 0)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.assertEqual(self.rp113.game_count, 2)
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        pool1 = Pool.objects.create(the_round=r,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=r,
                                    name='Variable')
        for rp in [self.rp11, self.rp13, self.rp15, self.rp17, self.rp19, self.rp111, self.rp113]:
            rp.pool = pool1
            rp.save()
        for rp in [self.rp12, self.rp14, self.rp16, self.rp18, self.rp110, self.rp112, new_rp]:
            rp.pool = pool2
            rp.save()
        tps1 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool1.roundplayer_set.all()]
        tps2 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool2.roundplayer_set.all()]
        mock_seed_games.return_value = [(pool1, {(t, None) for t in tps1}, []),
                                        (pool2, {(t, None) for t in tps2}, [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # Form should be for one game in each of the two pools
        self.assertContains(response, 'fixed-R1')
        self.assertContains(response, 'R1GB')
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Cleanup
        new_rp.delete()
        tp.delete()
        for rp in r.roundplayer_set.all():
            rp.pool = None
            rp.save()
        r.game_set.all().delete()
        r.pool_set.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])
        self.t1.power_assignment = PowerAssignMethods.AUTO
        self.t1.save()

    def test_seed_games_with_colliding_pool_prefixes(self):
        """After a postponement distinct pools can truncate to the same game name."""
        self.t1.seed_games = True
        self.t1.save(update_fields=['seed_games'])
        first = self.r11
        second = Round.objects.create(tournament=self.t1, dias=first.dias,
                                      scoring_system=first.scoring_system,
                                      start=first.start + dt.timedelta(hours=4))
        TournamentPlayer.objects.create(player=self.p14, tournament=self.t1)
        RoundPlayer.objects.create(player=self.p14, the_round=first)
        first.roundplayer_set.update(game_count=1)
        players = list(first.roundplayer_set.order_by('pk').values_list('player_id', flat=True))
        for player_id in players:
            RoundPlayer.objects.create(player_id=player_id, the_round=second)
        # One fixed-size pool and one variable-size pool in each round.
        for r, letter in [(first, 'a'), (second, 'b')]:
            fixed = Pool.objects.create(the_round=r, board_count=1, name=f'championship-pool-{letter}')
            other = Pool.objects.create(the_round=r, name='Open')
            r.roundplayer_set.filter(player_id__in=players[:7]).update(pool=fixed)
            r.roundplayer_set.filter(player_id__in=players[7:]).update(pool=other)

        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        url = reverse('create_seeded_games', args=(self.t1.pk, 1))
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        original = first.game_set.get(pool__board_count=1)
        self.assertEqual(original.name, 'championship-pool-R1')
        first.start = second.start + dt.timedelta(hours=3)
        first.save(update_fields=['start'])
        self.assertEqual(second.number(), 1)
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        new_game = second.game_set.get(pool__board_count=1)
        self.assertEqual(new_game.name, 'championship-po-R1-2')
        detail = self.client.get(original.get_absolute_url(), secure=True)
        self.assertEqual(detail.context['game'], original)
        self.assertEqual(len(set(self.t1.game_set().values_list('name', flat=True))), 4)
        response = self.client.get(reverse('board_call_csv', args=(self.t1.pk, 1)), secure=True)
        for game in second.game_set.all():
            game.full_clean()
            self.assertContains(response, f',{game.name},', count=7)

    def test_seed_games_after_round_postponed(self):
        """A round's number can change after its games have been named."""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        url = reverse('create_seeded_games', args=(self.t3.pk, 1))
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        original = self.r31.game_set.get()
        self.assertEqual(original.name, 'R1GA')
        self.r31.start = self.r32.start + dt.timedelta(hours=3)
        self.r31.save(update_fields=['start'])
        self.assertEqual(self.r32.number(), 1)
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        new_game = self.r32.game_set.get()
        self.assertEqual(new_game.name, 'R1GA-2')
        self.assertEqual(self.t3.game_set().get(name=original.name), original)
        # Replacing this round should free its own game name.
        self.assertEqual(self.client.post(url, secure=True).status_code, 302)
        self.assertEqual(self.r32.game_set.get().name, new_game.name)

    @patch('tournament.round_views._seed_games')
    def test_seed_games_and_powers_with_pools(self, mock_seed_games):
        self.assertEqual(self.t1.power_assignment, PowerAssignMethods.AUTO)
        r = self.t1.round_numbered(1)
        self.assertFalse(r.game_set.exists())
        tp = TournamentPlayer.objects.create(player=self.p14,
                                             tournament=self.t1)
        new_rp = RoundPlayer.objects.create(player=self.p14,
                                            the_round=self.r11)
        self.assertEqual(self.rp112.game_count, 0)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.assertEqual(self.rp113.game_count, 2)
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        pool1 = Pool.objects.create(the_round=r,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=r,
                                    name='Variable')
        for rp in [self.rp11, self.rp13, self.rp15, self.rp17, self.rp19, self.rp111, self.rp113]:
            rp.pool = pool1
            rp.save()
        for rp in [self.rp12, self.rp14, self.rp16, self.rp18, self.rp110, self.rp112, new_rp]:
            rp.pool = pool2
            rp.save()
        tps1 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool1.roundplayer_set.all()]
        tps2 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool2.roundplayer_set.all()]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(pool1, set(zip(tps1, powers)), []),
                                        (pool2, set(zip(tps2, powers)), [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # Form should be for one game in each of the two pools
        self.assertContains(response, 'fixed-R1')
        self.assertContains(response, 'R1GB')
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Cleanup
        new_rp.delete()
        tp.delete()
        for rp in r.roundplayer_set.all():
            rp.pool = None
            rp.save()
        r.game_set.all().delete()
        r.pool_set.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_override_power_assignment(self, mock_seed_games):
        self.assertEqual(self.t1.power_assignment, PowerAssignMethods.AUTO)
        r = self.t1.round_numbered(1)
        self.assertFalse(r.game_set.exists())
        tp = TournamentPlayer.objects.create(player=self.p14,
                                             tournament=self.t1)
        new_rp = RoundPlayer.objects.create(player=self.p14,
                                            the_round=self.r11)
        self.assertEqual(self.rp112.game_count, 0)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.assertEqual(self.rp113.game_count, 2)
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        pool1 = Pool.objects.create(the_round=r,
                                    name='Fixed',
                                    power_assignment=PowerAssignMethods.MANUAL,
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=r,
                                    name='Variable')
        for rp in [self.rp11, self.rp13, self.rp15, self.rp17, self.rp19, self.rp111, self.rp113]:
            rp.pool = pool1
            rp.save()
        for rp in [self.rp12, self.rp14, self.rp16, self.rp18, self.rp110, self.rp112, new_rp]:
            rp.pool = pool2
            rp.save()
        tps1 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool1.roundplayer_set.all()]
        tps2 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool2.roundplayer_set.all()]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(pool1, {(t, None) for t in tps1}, []),
                                        (pool2, set(zip(tps2, powers)), [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # 2 Games should be created, 1 in each Pool
        gs1 = pool1.game_set.all()
        self.assertEqual(gs1.count(), 1)
        for gp in gs1.first().gameplayer_set.all():
            self.assertIsNone(gp.power)
        gs2 = pool2.game_set.all()
        self.assertEqual(gs2.count(), 1)
        for gp in gs2.first().gameplayer_set.all():
            self.assertIsNotNone(gp.power)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Cleanup
        new_rp.delete()
        tp.delete()
        for rp in r.roundplayer_set.all():
            rp.pool = None
            rp.save()
        r.game_set.all().delete()
        r.pool_set.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])

    def _seed_two_pools(self, mock_seed_games, pool1_assignment, pool1_seeded_powers):
        """
        Seed round 1 of t1 with one game in each of two pools, returning the two pools.

        pool1 overrides the tournament's power assignment with pool1_assignment.
        pool1_seeded_powers and the tournament's setting determine whether the
        (mock) seeder provides powers for pool1 and pool2, respectively.
        """
        r = self.r11
        self.assertFalse(r.game_set.exists())
        self.new_tp = TournamentPlayer.objects.create(player=self.p14, tournament=self.t1)
        self.new_rp = RoundPlayer.objects.create(player=self.p14, the_round=r)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        pool1 = Pool.objects.create(the_round=r,
                                    name='Fixed',
                                    power_assignment=pool1_assignment,
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=r, name='Variable')
        for rp in [self.rp11, self.rp13, self.rp15, self.rp17, self.rp19, self.rp111, self.rp113]:
            rp.pool = pool1
            rp.save()
        for rp in [self.rp12, self.rp14, self.rp16, self.rp18, self.rp110, self.rp112, self.new_rp]:
            rp.pool = pool2
            rp.save()
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        seeded = []
        for pool, with_powers in [(pool1, pool1_seeded_powers),
                                  (pool2, self.t1.power_assignment == PowerAssignMethods.AUTO)]:
            tps = [self.t1.tournamentplayer_set.get(player=rp.player) for rp in pool.roundplayer_set.all()]
            seeded.append((pool, set(zip(tps, powers if with_powers else [None] * 7)), []))
        mock_seed_games.return_value = seeded
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games', args=(self.t1.pk, 1)), secure=True, follow=True)
        self.assertEqual(response.status_code, 200)
        return pool1, pool2

    def _clean_up_two_pools(self):
        self.new_rp.delete()
        self.new_tp.delete()
        for rp in self.r11.roundplayer_set.all():
            rp.pool = None
            rp.save()
        self.r11.game_set.all().delete()
        self.r11.pool_set.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_pool_overrides_to_preferences(self, mock_seed_games):
        """A pool using PREFERENCES in an AUTO tournament should have powers assigned from preferences"""
        self.assertEqual(self.t1.power_assignment, PowerAssignMethods.AUTO)
        pool1, pool2 = self._seed_two_pools(mock_seed_games, PowerAssignMethods.PREFERENCES, False)
        for pool in [pool1, pool2]:
            with self.subTest(pool=pool.name):
                for gp in pool.game_set.get().gameplayer_set.all():
                    self.assertIsNotNone(gp.power)
        self._clean_up_two_pools()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_pool_overrides_preferences(self, mock_seed_games):
        """A pool using AUTO in a PREFERENCES tournament should keep the seeder's powers"""
        self.t1.power_assignment = PowerAssignMethods.PREFERENCES
        self.t1.save(update_fields=['power_assignment'])
        pool1, pool2 = self._seed_two_pools(mock_seed_games, PowerAssignMethods.AUTO, True)
        seeded = {tp.player: power for tp, power in mock_seed_games.return_value[0][1]}
        for gp in pool1.game_set.get().gameplayer_set.all():
            self.assertEqual(gp.power, seeded[gp.player])
        # The other pool follows the tournament setting
        for gp in pool2.game_set.get().gameplayer_set.all():
            self.assertIsNotNone(gp.power)
        self._clean_up_two_pools()
        self.t1.power_assignment = PowerAssignMethods.AUTO
        self.t1.save(update_fields=['power_assignment'])

    @patch('tournament.round_views._seed_games')
    def test_seed_games_set_is_top_board(self, mock_seed_games):
        self.assertEqual(self.t1.power_assignment, PowerAssignMethods.AUTO)
        r = self.t1.round_numbered(1)
        self.assertFalse(r.game_set.exists())
        tp = TournamentPlayer.objects.create(player=self.p14,
                                             tournament=self.t1)
        new_rp = RoundPlayer.objects.create(player=self.p14,
                                            the_round=self.r11)
        self.assertEqual(self.rp112.game_count, 0)
        self.rp112.game_count = 1
        self.rp112.save(update_fields=['game_count'])
        self.assertEqual(self.rp113.game_count, 2)
        self.rp113.game_count = 1
        self.rp113.save(update_fields=['game_count'])
        pool1 = Pool.objects.create(the_round=r,
                                    name='Top Board',
                                    board_count=1,
                                    determines_top_rankings=1)
        pool2 = Pool.objects.create(the_round=r,
                                    name='Variable')
        for rp in [self.rp11, self.rp13, self.rp15, self.rp17, self.rp19, self.rp111, self.rp113]:
            rp.pool = pool1
            rp.save()
        for rp in [self.rp12, self.rp14, self.rp16, self.rp18, self.rp110, self.rp112, new_rp]:
            rp.pool = pool2
            rp.save()
        tps1 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool1.roundplayer_set.all()]
        tps2 = [self.t1.tournamentplayer_set.get(player=rp.player)
                for rp in pool2.roundplayer_set.all()]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(pool1, set(zip(tps1, powers)), []),
                                        (pool2, set(zip(tps2, powers)), [])]
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t1.pk, 1)),
                                    secure=True, follow=True)
        # 2 Games should be created, 1 in each Pool
        gs1 = pool1.game_set.all()
        self.assertEqual(gs1.count(), 1)
        self.assertEqual(gs1.first().is_top_board, True)
        gs2 = pool2.game_set.all()
        self.assertEqual(gs2.count(), 1)
        self.assertEqual(gs2.first().is_top_board, False)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Cleanup
        new_rp.delete()
        tp.delete()
        for rp in r.roundplayer_set.all():
            rp.pool = None
            rp.save()
        r.game_set.all().delete()
        r.pool_set.all().delete()
        self.rp112.game_count = 0
        self.rp112.save(update_fields=['game_count'])
        self.rp113.game_count = 2
        self.rp113.save(update_fields=['game_count'])

    def test_seed_games_post_no_change(self):
        """Just accept the generated seeding"""
        # Eight players, one sitting out, AUTO power assignment
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        self._set_emails_for_roundplayers(self.r32.roundplayer_set.all())
        outbox_before = len(mail.outbox)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t3.pk, 2)))
        for gp in g.gameplayer_set.all():
            self.assertNotEqual(gp.score, 0.0)
            rp = RoundPlayer.objects.get(player=gp.player,
                                         the_round=self.r32)
            self.assertNotEqual(rp.score, 0.0)
            tp = TournamentPlayer.objects.get(player=gp.player,
                                              tournament=self.t3)
            self.assertNotEqual(tp.score, 0.0)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.assertEqual(7, len(mail.outbox[-1].bcc))
        # Clean up
        g.delete()

    @patch('tournament.round_views.requests.post',
           side_effect=requests.exceptions.ConnectionError)
    def test_seed_games_post_discord_fails(self, mock_post):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        self.t3.discord_url = 'https://discord.example/webhook'
        self.t3.save(update_fields=['discord_url'])
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        for p, power in [(self.p1, self.turkey), (self.p3, self.russia),
                         (self.p4, self.italy), (self.p5, self.germany),
                         (self.p6, self.france), (self.p7, self.england),
                         (self.p9, self.austria)]:
            GamePlayer.objects.create(player=p, game=g, power=power)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        with self.assertLogs('tournament.round_views', level='WARNING'):
            response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                        urlencode(data),
                                        secure=True,
                                        content_type='application/x-www-form-urlencoded',
                                        follow=True)
        self.assertTemplateUsed(response, 'rounds/board_call.html')
        self.assertContains(response, 'The board call could not be posted to Discord.')
        # Clean up
        g.delete()
        self.t3.discord_url = ''
        self.t3.save(update_fields=['discord_url'])

    @patch('tournament.round_views.send_board_call_email', return_value=(2, 3))
    def test_seed_games_post_email_fails(self, mock_send):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        for p, power in [(self.p1, self.turkey), (self.p3, self.russia),
                         (self.p4, self.italy), (self.p5, self.germany),
                         (self.p6, self.france), (self.p7, self.england),
                         (self.p9, self.austria)]:
            GamePlayer.objects.create(player=p, game=g, power=power)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded',
                                    follow=True)
        mock_send.assert_called_once()
        self.assertTemplateUsed(response, 'rounds/board_call.html')
        self.assertContains(response, '2 of 3 board call emails failed to send.')
        # Clean up
        g.delete()

    def test_seed_games_post_at_board(self):
        """With AT_BOARD, the games can be saved and announced without powers"""
        self.t3.power_assignment = PowerAssignMethods.AT_BOARD
        self.t3.save(update_fields=['power_assignment'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        for p in [self.p1, self.p3, self.p4, self.p5, self.p6, self.p7, self.p9]:
            GamePlayer.objects.create(player=p, game=g)
        self._set_emails_for_roundplayers(self.r32.roundplayer_set.all())
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = ''
        outbox_before = len(mail.outbox)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded',
                                    follow=True)
        self.assertTemplateUsed(response, 'rounds/board_call.html')
        self.assertContains(response, 'Power TBD', count=7)
        self.assertFalse(g.gameplayer_set.filter(power__isnull=False).exists())
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertEqual(mail.outbox[-1].body.count('Power TBD'), 7)
        # Clean up
        g.delete()

    def test_board_call_by_player_powers_tbd(self):
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=self.p1, game=g)
        response = self.client.get(reverse('board_call_by_player', args=(self.t3.pk, 2)),
                                   secure=True)
        self.assertContains(response, 'Power TBD in game T3R2G1')
        self.assertNotContains(response, 'None')
        # Clean up
        g.delete()

    def test_seed_games_at_board_instructions(self):
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        for p in [self.p1, self.p3, self.p4, self.p5, self.p6, self.p7, self.p9]:
            GamePlayer.objects.create(player=p, game=g)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        url = reverse('seed_games', args=(self.t3.pk, 2))
        for method, expected in [(PowerAssignMethods.MANUAL, False),
                                 (PowerAssignMethods.AT_BOARD, True)]:
            with self.subTest(method=method):
                self.t3.power_assignment = method
                self.t3.save(update_fields=['power_assignment'])
                response = self.client.get(url, secure=True)
                self.assertContains(response, f'Assign Powers for Round 2 of {self.t3} - DipTV')
                if expected:
                    self.assertContains(response, 'Powers are being assigned at the board.')
                    self.assertContains(response, f'<a href="{self.r32.get_absolute_url()}">round page</a>')
                else:
                    self.assertNotContains(response, 'Powers are being assigned at the board.')
        # Clean up
        g.delete()

    def test_detail_assign_powers_link(self):
        url = reverse('round_detail', args=(self.t3.pk, 2))
        assign_url = reverse('seed_games', args=(self.t3.pk, 2))
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(url, secure=True)
        self.assertNotContains(response, f'href="{assign_url}"')
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        response = self.client.get(url, secure=True)
        self.assertContains(response, f'href="{assign_url}"')
        # Clean up
        g.delete()

    def test_seed_games_post_board_call_sent_once(self):
        """Saving the powers again shouldn't resend the board call"""
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        self.assertFalse(self.r32.board_call_sent)
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        for p, power in [(self.p1, self.turkey), (self.p3, self.russia),
                         (self.p4, self.italy), (self.p5, self.germany),
                         (self.p6, self.france), (self.p7, self.england),
                         (self.p9, self.austria)]:
            GamePlayer.objects.create(player=p, game=g, power=power)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        self._set_emails_for_roundplayers(self.r32.roundplayer_set.all())
        url = reverse('seed_games', args=(self.t3.pk, 2))
        outbox_before = len(mail.outbox)
        self.client.post(url,
                         urlencode(data),
                         secure=True,
                         content_type='application/x-www-form-urlencoded')
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.r32.refresh_from_db()
        self.assertTrue(self.r32.board_call_sent)
        response = self.client.post(url,
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded',
                                    follow=True)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertContains(response, 'The board call was not sent again.')
        # Clean up
        g.delete()

    def test_seed_games_post_change_players(self):
        """Change the power assignment"""
        # Eight players, one sitting out, AUTO power assignment
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        gp1 = GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        gp2 = GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        gp3 = GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        gp4 = GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        gp5 = GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        gp6 = GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        gp7 = GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        self._set_emails_for_roundplayers(self.r32.roundplayer_set.all())
        outbox_before = len(mail.outbox)
        powers = {gp1: self.austria,
                  gp2: self.turkey,
                  gp3: self.england,
                  gp4: self.russia,
                  gp5: self.france,
                  gp6: self.italy,
                  gp7: self.germany}
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': g.name,
                'form-0-the_set': str(g.the_set.pk)}
        for gp, p in powers.items():
            data[f'form-0-{gp.pk}'] = str(p.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t3.pk, 2)))
        # And power assignments for the 7 GamePlayers
        for gp, p in powers.items():
            gp.refresh_from_db()
            self.assertEqual(gp.power, p)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.assertEqual(7, len(mail.outbox[-1].bcc))
        # Clean up
        g.delete()

    def test_seed_games_post_no_player_change(self):
        """Change something other than the players"""
        # Eight players, one sitting out, AUTO power assignment
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        self._set_emails_for_roundplayers(self.r32.roundplayer_set.all())
        outbox_before = len(mail.outbox)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': 'NewName',
                'form-0-the_set': str(self.gibsons.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t3.pk, 2)))
        # Check Game name and Set
        g.refresh_from_db()
        self.assertEqual(g.name, 'NewName')
        self.assertEqual(g.the_set, self.gibsons)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.assertEqual(7, len(mail.outbox[-1].bcc))
        # Clean up
        g.delete()

    def test_seed_games_post_multi_game_order_alignment(self):
        """POST updates should stay aligned with the formset game ordering."""
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # Create in reverse name order so ordering is driven by queryset, not creation order.
        g2 = Game.objects.create(name='T3R2G2',
                                 started_at=self.r32.start,
                                 is_finished=True,
                                 the_round=self.r32,
                                 the_set=self.ah)
        g1 = Game.objects.create(name='T3R2G1',
                                 started_at=self.r32.start,
                                 is_finished=True,
                                 the_round=self.r32,
                                 the_set=self.ah)

        game_players = {
            g1: [
                GamePlayer.objects.create(player=self.p1, game=g1, power=self.turkey),
                GamePlayer.objects.create(player=self.p3, game=g1, power=self.russia),
                GamePlayer.objects.create(player=self.p4, game=g1, power=self.italy),
                GamePlayer.objects.create(player=self.p5, game=g1, power=self.germany),
                GamePlayer.objects.create(player=self.p6, game=g1, power=self.france),
                GamePlayer.objects.create(player=self.p7, game=g1, power=self.england),
                GamePlayer.objects.create(player=self.p9, game=g1, power=self.austria),
            ],
            g2: [
                GamePlayer.objects.create(player=self.p1, game=g2, power=self.austria),
                GamePlayer.objects.create(player=self.p3, game=g2, power=self.england),
                GamePlayer.objects.create(player=self.p4, game=g2, power=self.france),
                GamePlayer.objects.create(player=self.p5, game=g2, power=self.germany),
                GamePlayer.objects.create(player=self.p6, game=g2, power=self.italy),
                GamePlayer.objects.create(player=self.p7, game=g2, power=self.russia),
                GamePlayer.objects.create(player=self.p9, game=g2, power=self.turkey),
            ],
        }

        expected_updates = {
            g1.pk: {
                'name': 'T3R2GA',
                'the_set': self.gibsons,
                'top_board': True,
                'external_url': 'https://example.com/alpha',
                'notes': 'alpha notes',
            },
            g2.pk: {
                'name': 'T3R2GB',
                'the_set': self.ah,
                'top_board': False,
                'external_url': 'https://example.com/beta',
                'notes': 'beta notes',
            },
        }

        data = {
            'form-TOTAL_FORMS': '2',
            'form-INITIAL_FORMS': '2',
            'form-MAX_NUM_FORMS': '1000',
            'form-MIN_NUM_FORMS': '0',
        }
        for i, game in enumerate(Game.objects.for_power_assignment().filter(the_round=self.r32)):
            expected = expected_updates[game.pk]
            data[f'form-{i}-name'] = expected['name']
            data[f'form-{i}-the_set'] = str(expected['the_set'].pk)
            if expected['top_board']:
                data[f'form-{i}-top_board'] = 'on'
            data[f'form-{i}-external_url'] = expected['external_url']
            data[f'form-{i}-notes'] = expected['notes']
            for gp in game_players[game]:
                data[f'form-{i}-{gp.pk}'] = str(gp.power.pk)

        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t3.pk, 2)))

        g1.refresh_from_db()
        g2.refresh_from_db()
        self.assertEqual(g1.name, expected_updates[g1.pk]['name'])
        self.assertEqual(g1.the_set, expected_updates[g1.pk]['the_set'])
        self.assertEqual(g1.is_top_board, expected_updates[g1.pk]['top_board'])
        self.assertEqual(g1.external_url, expected_updates[g1.pk]['external_url'])
        self.assertEqual(g1.notes, expected_updates[g1.pk]['notes'])
        self.assertEqual(g2.name, expected_updates[g2.pk]['name'])
        self.assertEqual(g2.the_set, expected_updates[g2.pk]['the_set'])
        self.assertEqual(g2.is_top_board, expected_updates[g2.pk]['top_board'])
        self.assertEqual(g2.external_url, expected_updates[g2.pk]['external_url'])
        self.assertEqual(g2.notes, expected_updates[g2.pk]['notes'])

        # Clean up
        g1.delete()
        g2.delete()

    def test_seed_games_post_invalid_game_name(self):
        """Eight players, one sitting out, AUTO power assignment"""
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        gp1 = GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        gp2 = GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        gp3 = GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        gp4 = GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        gp5 = GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        gp6 = GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        gp7 = GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        powers = {gp1: self.austria,
                  gp2: self.turkey,
                  gp3: self.england,
                  gp4: self.russia,
                  gp5: self.france,
                  gp6: self.italy,
                  gp7: self.germany}
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': 'S P A C E',
                'form-0-the_set': str(self.gibsons.pk)}
        for gp, p in powers.items():
            data[f'form-0-{gp.pk}'] = str(p.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Check error(s)
        self.assertEqual(len(response.context['formset'].errors[0]['name']), 1)
        self.assertIn('Game names cannot contain ',
                      response.context['formset'].errors[0]['name'][0])
        # Clean up
        g.delete()

    def test_seed_games_post_duplicate_game_name_in_tournament(self):
        """Model-level uniqueness should be handled by the full_clean() error path."""
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # Existing game in another round of the same tournament.
        duplicate_name = self.r31.game_set.first().name
        # Game in target round that we'll try to rename to the duplicate.
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': duplicate_name,
                'form-0-the_set': str(self.gibsons.pk)}
        for gp in g.gameplayer_set.all():
            data[f'form-0-{gp.pk}'] = str(gp.power.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        self.assertContains(response, 'Game names must be unique within the tournament')
        # Clean up
        g.delete()

    def test_seed_games_post_invalid_power(self):
        """Eight players, one sitting out, AUTO power assignment"""
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        gp1 = GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        gp2 = GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        gp3 = GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        gp4 = GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        gp5 = GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        gp6 = GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        gp7 = GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        powers = {gp1: self.austria,
                  gp2: self.turkey,
                  gp3: self.england,
                  gp4: self.russia,
                  gp5: self.france,
                  gp6: self.italy,
                  gp7: self.germany}
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': 'NewName',
                'form-0-the_set': str(self.gibsons.pk)}
        for gp, p in powers.items():
            data[f'form-0-{gp.pk}'] = str(p.pk)
        data[f'form-0-{gp5.pk}'] = '99'
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Check error(s)
        self.assertIn('Select a valid choice. That choice is not one of the available choices.',
                      response.context['formset'].errors[0][str(gp5.pk)])
        # Clean up
        g.delete()

    def test_seed_games_post_duplicate_power(self):
        """Eight players, one sitting out, AUTO power assignment"""
        self.assertEqual(self.r32.game_set.count(), 0)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        # We need the Game to already exist
        g = Game.objects.create(name='T3R2G1',
                                started_at=self.r32.start,
                                is_finished=True,
                                the_round=self.r32,
                                the_set=GameSet.objects.get(name='Avalon Hill'))
        gp1 = GamePlayer.objects.create(player=self.p1, game=g, power=self.turkey)
        gp2 = GamePlayer.objects.create(player=self.p3, game=g, power=self.russia)
        gp3 = GamePlayer.objects.create(player=self.p4, game=g, power=self.italy)
        gp4 = GamePlayer.objects.create(player=self.p5, game=g, power=self.germany)
        gp5 = GamePlayer.objects.create(player=self.p6, game=g, power=self.france)
        gp6 = GamePlayer.objects.create(player=self.p7, game=g, power=self.england)
        gp7 = GamePlayer.objects.create(player=self.p9, game=g, power=self.austria)
        powers = {gp1: self.austria,
                  gp2: self.turkey,
                  gp3: self.england,
                  gp4: self.russia,
                  gp5: self.italy,
                  gp6: self.italy,
                  gp7: self.germany}
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-name': 'NewName',
                'form-0-the_set': str(self.gibsons.pk)}
        for gp, p in powers.items():
            data[f'form-0-{gp.pk}'] = str(p.pk)
        data = urlencode(data)
        response = self.client.post(reverse('seed_games', args=(self.t3.pk, 2)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Check error(s)
        self.assertIn('Power Italy appears more than once',
                      response.context['formset'].errors[0]['__all__'])
        self.assertContains(response, '<td><ul class="errorlist nonfield">', count=1)
        # Clean up
        g.delete()

    def test_create_games_not_logged_in(self):
        response = self.client.get(reverse('create_games',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_create_games(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_games',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')

    def test_create_games_no_players(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_games',
                                           args=(self.t2.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')

    def test_create_games_when_games_exist(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_games',
                                           args=(self.t3.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')

    def test_create_games_with_pools(self):
        r = self.t4.round_numbered(1)
        pool1 = Pool.objects.create(the_round=r,
                                    name='Fixed',
                                    board_count=1)
        pool2 = Pool.objects.create(the_round=r,
                                    name='Variable')
        self.assertEqual(r.game_set.count(), 2)
        # Last game in pool2, rest in pool1
        g1 = r.game_set.first()
        g1.pool = pool2
        g1.save()
        g2 = r.game_set.last()
        g2.pool = pool1
        g2.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_games',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')
        # Games from every Pool should be in the form
        self.assertContains(response, g1.name)
        self.assertContains(response, g2.name)
        # Cleanup
        for g in r.game_set.all():
            g.pool = None
            g.save()
        r.pool_set.all().delete()

    def test_create_games_when_games_exist_powers_unassigned(self):
        r = self.t3.round_numbered(1)
        g = r.game_set.first()
        # Unassign powers to GamePlayers
        powers = {}
        for gp in g.gameplayer_set.all():
            powers[gp] = gp.power
            gp.power = None
            gp.save(update_fields=['power'])
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('create_games',
                                           args=(self.t3.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')
        # Clean-up
        for gp in g.gameplayer_set.all():
            gp.power = powers[gp]
            gp.save(update_fields=['power'])

    def test_create_games_post(self):
        """Simple case - no pre-existing Games. Create one"""
        self.assertEqual(self.r11.game_set.count(), 0)
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        self._set_emails_for_roundplayers(powers.values())
        outbox_before = len(mail.outbox)
        URL = 'http://example.com/test.html'
        NOTE = 'New Game notes'
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': '',
                'form-0-name': 'NewName',
                'form-0-external_url': URL,
                'form-0-notes': NOTE,
                'form-0-the_set': str(self.gibsons.pk),
                'form-1-game_id': '',
                'form-1-name': '',
                'form-1-external_url': '',
                'form-1-notes': '',
                'form-1-the_set': ''}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
            # Include a blank form in the formset
            data[f'form-1-{p.name}'] = ''
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should re-direct to the board call page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t1.pk, 1)))
        # The one Game should now exist
        self.assertEqual(self.r11.game_set.count(), 1)
        g = self.r11.game_set.get()
        self.assertEqual(g.name, 'NewName')
        self.assertEqual(g.the_set, self.gibsons)
        self.assertEqual(g.external_url, URL)
        self.assertEqual(g.notes, NOTE)
        self.assertEqual(g.gameplayer_set.count(), 7)
        for p, rp in powers.items():
            self.assertEqual(g.gameplayer_set.filter(power=p, player=rp.player).count(), 1)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.assertEqual(7, len(mail.outbox[-1].bcc))
        # Clean up
        self.r11.game_set.all().delete()

    def test_create_games_hidden_field_errors_rendered(self):
        """Hidden game_id errors should be visible in create_games template."""
        self.assertEqual(self.r11.game_set.count(), 0)
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': 'not-an-int',
                'form-0-name': 'NewName',
                'form-0-external_url': '',
                'form-0-notes': '',
                'form-0-the_set': str(self.gibsons.pk)}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/create_games.html')
        # The hidden field's error should be shown with the row's other errors
        self.assertContains(response,
                            '<td><ul class="errorlist nonfield"><li>(Hidden field game_id) Enter a whole number.</li></ul></td>',
                            html=True)

    def test_create_games_post_modify_players(self):
        """Change players or power assignments"""
        self.assertEqual(self.r11.game_set.count(), 0)
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        self._set_emails_for_roundplayers(powers.values())
        outbox_before = len(mail.outbox)
        g = Game.objects.create(the_round=self.r11,
                                name='Existing',
                                the_set=self.gibsons,
                                external_url='http://example.com/old.html')
        for p, rp in powers.items():
            # Swap England and Russia
            if p == self.england:
                GamePlayer.objects.create(game=g,
                                          power=self.russia,
                                          player=rp.player)
            elif p == self.russia:
                GamePlayer.objects.create(game=g,
                                          power=self.england,
                                          player=rp.player)
            else:
                GamePlayer.objects.create(game=g,
                                          power=p,
                                          player=rp.player)
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': str(g.id),
                'form-0-name': g.name,
                'form-0-external_url': g.external_url,
                'form-0-notes': g.notes,
                'form-0-the_set': str(g.the_set.pk),
                # Include a blank form in the formset
                'form-1-game_id': '',
                'form-1-name': '',
                'form-1-external_url': '',
                'form-1-notes': '',
                'form-1-the_set': ''}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
            data[f'form-1-{p.name}'] = ''
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should re-direct to the board call page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t1.pk, 1)))
        # The one Game should still exist
        self.assertEqual(self.r11.game_set.count(), 1)
        g = self.r11.game_set.get()
        self.assertEqual(g.gameplayer_set.count(), 7)
        for p, rp in powers.items():
            self.assertEqual(g.gameplayer_set.filter(power=p, player=rp.player).count(), 1)
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.assertEqual(7, len(mail.outbox[-1].bcc))
        # Clean up
        self.r11.game_set.all().delete()

    def _create_r11_game(self):
        """Create a Game in r11 with seven players who have email addresses"""
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        self._set_emails_for_roundplayers(powers.values())
        g = Game.objects.create(the_round=self.r11,
                                name='Existing',
                                the_set=self.gibsons)
        for p, rp in powers.items():
            GamePlayer.objects.create(game=g, power=p, player=rp.player)
        return g, powers

    def test_create_games_post_modify_players_board_call_already_sent(self):
        """Changing players after the board call was sent shouldn't resend it (#417)"""
        g, powers = self._create_r11_game()
        self.r11.board_call_sent = True
        self.r11.save(update_fields=['board_call_sent'])
        # Swap England and Russia
        powers[self.england], powers[self.russia] = powers[self.russia], powers[self.england]
        data = {'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': str(g.id),
                'form-0-name': g.name,
                'form-0-external_url': g.external_url,
                'form-0-notes': g.notes,
                'form-0-the_set': str(g.the_set.pk)}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
        outbox_before = len(mail.outbox)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    urlencode(data),
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(g.gameplayer_set.get(power=self.england).player, powers[self.england].player)
        self.assertEqual(len(mail.outbox), outbox_before)
        self.assertEqual([str(m) for m in get_messages(response.wsgi_request)],
                         ['The board call was not sent again. Use the button below to resend it.'])
        # Clean up
        self.r11.game_set.all().delete()

    def test_create_games_post_modify_non_players(self):
        """Change attributes other than players and power assignments"""
        self.assertEqual(self.r11.game_set.count(), 0)
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        self._set_emails_for_roundplayers(powers.values())
        outbox_before = len(mail.outbox)
        g = Game.objects.create(the_round=self.r11,
                                name='Existing',
                                the_set=self.gibsons,
                                external_url='http://example.com/old.html')
        for p, rp in powers.items():
            GamePlayer.objects.create(game=g,
                                      power=p,
                                      player=rp.player)
        URL = 'http://example.com/new.html'
        NOTE = 'Some note'
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': str(g.id),
                'form-0-name': 'NewName',
                'form-0-external_url': URL,
                'form-0-notes': NOTE,
                'form-0-the_set': str(self.ah.pk),
                'form-1-game_id': '',
                'form-1-name': '',
                'form-1-external_url': '',
                'form-1-notes': '',
                'form-1-the_set': ''}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
            # Include a blank form in the formset
            data[f'form-1-{p.name}'] = ''
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should re-direct to the board call page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t1.pk, 1)))
        # The one Game should still exist
        self.assertEqual(self.r11.game_set.count(), 1)
        g = self.r11.game_set.get()
        self.assertEqual(g.name, 'NewName')
        self.assertEqual(g.the_set, self.ah)
        self.assertEqual(g.external_url, URL)
        self.assertEqual(g.notes, NOTE)
        self.assertEqual(g.gameplayer_set.count(), 7)
        for p, rp in powers.items():
            self.assertEqual(g.gameplayer_set.filter(power=p, player=rp.player).count(), 1)
        self.assertEqual(len(mail.outbox), outbox_before)
        # Clean up
        self.r11.game_set.all().delete()

    def test_create_games_modify_two_games(self):
        """Check that multiple games can be changed in different ways"""
        self.assertEqual(self.r11.game_set.count(), 0)
        powers = {self.austria: self.rp11,
                  self.turkey: self.rp12,
                  self.england: self.rp13,
                  self.russia: self.rp15,
                  self.italy: self.rp16,
                  self.france: self.rp17,
                  self.germany: self.rp19}
        self._set_emails_for_roundplayers(powers.values())
        outbox_before = len(mail.outbox)
        g1 = Game.objects.create(the_round=self.r11,
                                 name='Existing1',
                                 the_set=self.gibsons,
                                 external_url='http://example.com/old.html')
        g2 = Game.objects.create(the_round=self.r11,
                                 name='Existing2',
                                 the_set=self.gibsons,
                                 external_url='http://example.com/old.html')
        for p, rp in powers.items():
            GamePlayer.objects.create(game=g1,
                                      power=p,
                                      player=rp.player)
            # Swap England and Russia in g2
            if p == self.england:
                GamePlayer.objects.create(game=g2,
                                          power=self.russia,
                                          player=rp.player)
            elif p == self.russia:
                GamePlayer.objects.create(game=g2,
                                          power=self.england,
                                          player=rp.player)
            else:
                GamePlayer.objects.create(game=g2,
                                          power=p,
                                          player=rp.player)
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': str(g1.id),
                'form-0-name': g1.name,
                # Change a non-player field in g1, too
                'form-0-external_url': '',
                'form-0-notes': g1.notes,
                'form-0-the_set': str(g1.the_set.pk),
                'form-1-game_id': str(g2.id),
                'form-1-name': g2.name,
                'form-1-external_url': g2.external_url,
                'form-1-notes': g2.notes,
                'form-1-the_set': str(g2.the_set.pk)}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
            data[f'form-1-{p.name}'] = str(rp.pk)
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t1.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # It should re-direct to the board call page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t1.pk, 1)))
        # The two Games should still exist
        self.assertEqual(self.r11.game_set.count(), 2)
        for g in self.r11.game_set.all():
            # GamePlayers should be set as expected
            self.assertEqual(g.gameplayer_set.count(), 7)
            for p, rp in powers.items():
                self.assertEqual(g.gameplayer_set.filter(power=p, player=rp.player).count(), 1)
        self.assertEqual(len(mail.outbox), outbox_before + 2)
        self.assertTrue(all('Board call for' in msg.subject for msg in mail.outbox[-2:]))
        self.assertTrue(all(len(msg.bcc) == 7 for msg in mail.outbox[-2:]))
        # Clean up
        self.r11.game_set.all().delete()

    def test_create_games_post_duplicate_name(self):
        """Duplicate a Game name in another Round of the same Tournament"""
        self.assertEqual(self.r21.game_set.count(), 0)
        self.assertEqual(self.r23.game_set.count(), 0)
        powers = {self.austria: self.rp21,
                  self.turkey: self.rp23,
                  self.england: self.rp24,
                  self.russia: self.rp25,
                  self.italy: self.rp26,
                  self.france: self.rp27,
                  self.germany: self.rp28}
        # Create a Game in round 1
        Game.objects.create(the_round=self.r21,
                            name="Duplicate",
                            the_set=self.gibsons)
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0',
                'form-0-game_id': '',
                'form-0-name': 'Duplicate',
                'form-0-external_url': 'http://example.com/game.html',
                'form-0-notes': '',
                'form-0-the_set': str(self.ah.pk),
                'form-1-game_id': '',
                'form-1-name': '',
                'form-1-external_url': '',
                'form-1-notes': '',
                'form-1-the_set': ''}
        for p, rp in powers.items():
            data[f'form-0-{p.name}'] = str(rp.pk)
            # Include a blank form in the formset
            data[f'form-1-{p.name}'] = ''
        data = urlencode(data)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_games', args=(self.t2.pk, 3)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # We should get an error due to the duplicate name
        self.assertTemplateUsed(response, 'rounds/create_games.html')
        self.assertContains(response, 'must be unique')
        # Clean up
        self.r21.game_set.all().delete()
        self.r23.game_set.all().delete()

    def test_game_scores_not_logged_in(self):
        response = self.client.get(reverse('game_scores',
                                           args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 302)

    def test_game_scores(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('game_scores',
                                           args=(self.t3.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/game_score.html')

    def test_game_scores_no_powers(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        g = self.t4.round_numbered(1).game_set.first()
        powers = {gp.pk: gp.power for gp in g.gameplayer_set.all()}
        g.gameplayer_set.update(power=None)
        try:
            response = self.client.get(reverse('game_scores',
                                               args=(self.t4.pk, 1)),
                                       secure=True)
        finally:
            for gp in g.gameplayer_set.all():
                gp.power = powers[gp.pk]
                gp.save(update_fields=['power'])
        self.assertEqual(response.status_code, 200)

    def test_game_scores_post(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        r = self.t4.round_numbered(1)
        g1 = r.game_set.first()
        g2 = r.game_set.last()
        data = {'form-TOTAL_FORMS': '2',
                'form-INITIAL_FORMS': '2',
                'form-MAX_NUM_FORMS': '1000',
                'form-MIN_NUM_FORMS': '0'}
        data['form-0-name'] = g1.name
        expected_scores = {}
        for gp in g1.gameplayer_set.all():
            # Leave game 1 scores unchanged
            data[f'form-0-{gp.power.name}'] = str(gp.score)
            expected_scores[gp] = gp.score
        data['form-1-name'] = g2.name
        for gp in g2.gameplayer_set.all():
            # Modify game 2 scores
            data[f'form-1-{gp.power.name}'] = str(gp.player.pk)
            expected_scores[gp] = gp.player.pk
        data = urlencode(data)
        response = self.client.post(reverse('game_scores', args=(self.t4.pk, 1)),
                                    data,
                                    secure=True,
                                    content_type='application/x-www-form-urlencoded')
        # Should redirect to the round index page
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('round_index', args=(self.t4.pk,)))
        # Game scores should be saved
        for g in r.game_set.all():
            for gp in g.gameplayer_set.all():
                with self.subTest(player=gp.player, game=g.name):
                    self.assertEqual(gp.score, expected_scores[gp])
        # Round scores should be recalculated
        for rp in r.roundplayer_set.all():
            with self.subTest(player=rp.player):
                self.assertEqual(rp.score, rp.player.pk)
        # Tournament scores should be recalculated
        for tp in self.t4.tournamentplayer_set.all():
            with self.subTest(player=tp.player):
                # p2 doesn't play at all
                if tp.player == self.p2:
                    self.assertEqual(tp.score, 0.0)
                else:
                    self.assertEqual(tp.score, tp.player.pk)

    def test_game_index(self):
        response = self.client.get(reverse('game_index',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'games/index.html')

    def test_board_call(self):
        response = self.client.get(reverse('board_call',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/board_call.html')
        # Roll call styles aren't needed here
        self.assertNotContains(response, 'readonly-look')

    def test_board_call_by_player(self):
        response = self.client.get(reverse('board_call_by_player',
                                           args=(self.t4.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'rounds/board_call_by_player.html')

    def test_board_calls_no_games(self):
        self.assertEqual(self.r32.game_set.count(), 0)
        for url_name in ['board_call', 'board_call_by_player']:
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name,
                                                   args=(self.t3.pk, self.r32.number())),
                                           secure=True)
                self.assertContains(response, 'No games exist in the round.')
                self.assertNotContains(response, '<dl>')

    def test_board_call_send_button(self):
        self._create_r11_game()
        url = reverse('board_call', args=(self.t1.pk, 1))
        send_url = reverse('send_board_call', args=(self.t1.pk, 1))
        response = self.client.get(url, secure=True)
        self.assertNotContains(response, send_url)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(url, secure=True)
        self.assertContains(response, f'action="{send_url}"')
        self.assertContains(response, 'Send Board Call')
        self.assertNotContains(response, 'Resend Board Call')
        self.r11.board_call_sent = True
        self.r11.save(update_fields=['board_call_sent'])
        response = self.client.get(url, secure=True)
        self.assertContains(response, 'Resend Board Call')
        # Clean up
        self.r11.game_set.all().delete()

    def test_send_board_call_not_logged_in(self):
        response = self.client.post(reverse('send_board_call', args=(self.t1.pk, 1)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response.url)

    def test_send_board_call_get(self):
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.get(reverse('send_board_call', args=(self.t1.pk, 1)),
                                   secure=True)
        self.assertEqual(response.status_code, 405)

    def test_send_board_call_no_games(self):
        self.assertFalse(self.r11.game_set.exists())
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('send_board_call', args=(self.t1.pk, 1)),
                                    secure=True)
        self.assertEqual(response.status_code, 404)

    def test_send_board_call(self):
        """The button resends the board call, even if it was already sent"""
        self._create_r11_game()
        self.r11.board_call_sent = True
        self.r11.save(update_fields=['board_call_sent'])
        outbox_before = len(mail.outbox)
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('send_board_call', args=(self.t1.pk, 1)),
                                    secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('board_call', args=(self.t1.pk, 1)))
        self.assertEqual(len(mail.outbox), outbox_before + 1)
        self.assertIn('Board call for', mail.outbox[-1].subject)
        self.r11.refresh_from_db()
        self.assertTrue(self.r11.board_call_sent)
        # Clean up
        self.r11.game_set.all().delete()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_uses_default_game_set(self, mock_seed_games):
        """seed_games uses Tournament.default_game_set when set"""
        self.assertEqual(self.r32.game_set.count(), 0)
        tps = [self.t3.tournamentplayer_set.get(player=rp.player)
               for rp in self.r32.roundplayer_set.all()[:7]]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(None, set(zip(tps, powers)), [])]
        # Set default_game_set to Avalon Hill
        self.t3.default_game_set = self.ah
        self.t3.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t3.pk, 2)),
                                    secure=True, follow=True)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Game should be created with the specified GameSet
        g = self.t3.round_numbered(2).game_set.get()
        self.assertEqual(g.the_set, self.ah)
        # Clean up
        g.delete()
        self.t3.default_game_set = None
        self.t3.save()

    @patch('tournament.round_views._seed_games')
    def test_seed_games_fallback_when_default_game_set_null(self, mock_seed_games):
        """seed_games falls back to hardcoded defaults when default_game_set is None"""
        self.assertEqual(self.r32.game_set.count(), 0)
        tps = [self.t3.tournamentplayer_set.get(player=rp.player)
               for rp in self.r32.roundplayer_set.all()[:7]]
        powers = [self.austria, self.england, self.france, self.germany,
                  self.italy, self.russia, self.turkey]
        mock_seed_games.return_value = [(None, set(zip(tps, powers)), [])]
        # Ensure default_game_set is None
        self.t3.default_game_set = None
        self.t3.save()
        self.client.login(username=self.USERNAME1, password=self.PWORD1)
        response = self.client.post(reverse('create_seeded_games',
                                            args=(self.t3.pk, 2)),
                                    secure=True, follow=True)
        self.assertTemplateUsed(response, 'rounds/seeded_games.html')
        # Game should use pk=1 (default Gibsons) since t3 is not virtual
        g = self.t3.round_numbered(2).game_set.get()
        self.assertEqual(g.the_set.pk, 1)
        # Clean up
        g.delete()

    @patch('tournament.round_views.requests.post')
    def test_send_board_call_to_discord_no_url_does_not_post(self, mock_post):
        self.t1.discord_url = ''
        self.t1.save(update_fields=['discord_url'])
        self.assertIs(True, _send_board_call_to_discord(self.r11))
        mock_post.assert_not_called()

    @patch('tournament.round_views.requests.post')
    def test_send_board_call_to_discord_posts_expected_payload(self, mock_post):
        self.t1.discord_url = 'https://discord.example/webhook'
        self.t1.save(update_fields=['discord_url'])
        self.assertIs(True, _send_board_call_to_discord(self.r11))
        mock_post.assert_called_once()
        self.assertEqual(mock_post.call_args.args[0], 'https://discord.example/webhook')
        self.assertIn('json', mock_post.call_args.kwargs)
        self.assertEqual(mock_post.call_args.kwargs['json']['username'], 'Diplomacy TV')
        self.assertIn('content', mock_post.call_args.kwargs['json'])
        self.assertIn('timeout', mock_post.call_args.kwargs)

    @patch('tournament.round_views.requests.post',
           side_effect=requests.exceptions.ConnectionError)
    def test_send_board_call_to_discord_connection_error(self, mock_post):
        self.t1.discord_url = 'https://discord.example/webhook'
        self.t1.save(update_fields=['discord_url'])
        with self.assertLogs('tournament.round_views', level='WARNING'):
            self.assertIs(False, _send_board_call_to_discord(self.r11))
        mock_post.assert_called_once()

    @patch('tournament.round_views.requests.post')
    def test_send_board_call_to_discord_error_status(self, mock_post):
        mock_post.return_value.raise_for_status.side_effect = requests.exceptions.HTTPError
        self.t1.discord_url = 'https://discord.example/webhook'
        self.t1.save(update_fields=['discord_url'])
        with self.assertLogs('tournament.round_views', level='WARNING'):
            self.assertIs(False, _send_board_call_to_discord(self.r11))
