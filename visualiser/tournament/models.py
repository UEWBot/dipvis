# Copyright (C) 2014, 2016 Chris Brand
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
Django models file for the Diplomacy Tournament Visualiser.
"""

import inspect
import random
import string
import sys
import uuid
from abc import ABC, abstractmethod
from collections import defaultdict
import datetime as dt
from operator import countOf, itemgetter
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import F, Max, Q, Sum
from django.db.models.signals import post_delete
from django.db.models.functions import Coalesce, Rank
from django.dispatch import receiver
from django.urls import reverse
from django.utils import formats
from django.utils import timezone as django_timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _, gettext_lazy
from django.utils.translation import ngettext

from tournament import backstabbr, webdip
# validate_sc_count() and validate_ranking() are no longer used except by migrations
from tournament.diplomacy import (FIRST_YEAR, TOTAL_SCS, WINNING_SCS, GameSet,
                                  GreatPower, SupplyCentre,
                                  validate_max_greatpowers,
                                  validate_max_supplycentres,
                                  validate_preference_string, validate_ranking,
                                  validate_sc_count, validate_year,
                                  validate_year_including_start)
from tournament.email import send_prefs_email
from tournament.game_scoring import G_SCORING_SYSTEMS, GameScoringSystem
from tournament.players import (EventKinds, MASK_ALL_BG, MASK_ROUND_ENDPOINTS,
                                MASK_SERIES_WINS, Player, add_player_bg)
from tournament.tournament_game_state import TournamentGameState
from tournament.wdd import WDD_BASE_RESULTS_URL, validate_wdd_tournament_id
from tournament.wdr import WDR_BASE_URL, validate_wdr_tournament_id


class Seasons(models.TextChoices):
    """Game turn season"""
    SPRING = 'S', gettext_lazy('spring')
    FALL = 'F', gettext_lazy('fall')


class Phases(models.TextChoices):
    """Game turn phase"""
    MOVEMENT = 'M', gettext_lazy('movement')
    RETREATS = 'R', gettext_lazy('retreats')
    # Use X for adjustments to simplify sorting
    ADJUSTMENTS = 'X', gettext_lazy('adjustments')


# Map a PHASE to its human-readable form
PHASE_STR = {
    Phases.MOVEMENT: 'M',
    Phases.RETREATS: 'R',
    Phases.ADJUSTMENTS: 'A',
}


class DrawSecrecy(models.TextChoices):
    """What is revealed about draw votes"""
    SECRET = 'S', gettext_lazy('Pass/Fail')
    COUNTS = 'C', gettext_lazy('Numbers for and against')


class BestCountryCriteria(models.TextChoices):
    """How Best Country awards are determined"""
    SCORE = 'S', gettext_lazy('Highest score')
    DOTS = 'D', gettext_lazy('Highest centre count')


class ScoringVisibility(models.TextChoices):
    """Which scores are shown"""
    CURRENT = 'C', gettext_lazy('"If all games ended now" scores')
    LAST_ROUND = 'R', gettext_lazy('Scores after the last finished round')
    SECRET = 'S', gettext_lazy('Scoring systems, scores, and ranks only visible to tournament managers')


class Formats(models.TextChoices):
    """Tournament formats"""
    FTF = 'F', gettext_lazy('Face to Face')
    VFTF = 'V', gettext_lazy('Virtual Face to Face')


class PowerAssignMethods(models.TextChoices):
    """How powers are assigned to players"""
    AUTO = 'A', gettext_lazy('Minimising playing the same power')
    MANUAL = 'M', gettext_lazy('Manually by the TD')
    PREFERENCES = 'P', gettext_lazy('Using player preferences and ranking')
    AT_BOARD = 'B', gettext_lazy('At the board')


class InvalidScoringSystem(Exception):
    """The specified scoring system name is not recognised"""
    pass


class InvalidYear(Exception):
    """The year provided is not a valid game year"""
    pass


class SCOwnershipsNotFound(Exception):
    """
    The required SupplyCentreOwnership objects were not found in the database.
    """
    pass


class InvalidPreferenceList(Exception):
    """The string does not represent a valid preference list."""
    pass


class PowerAlreadyAssigned(Exception):
    """The GamePlayer already has a power assigned to them."""
    pass


class InvalidPowerAssignmentMethod(Exception):
    """The Tournament does not need player input to assign powers."""
    pass


def _save_score(obj, score):
    """
    Save a score in an object (Team, TournamentPlayer, RoundPlayer, or GamePlayer).

    Always sets the calculated_score attribute.
    Also sets the score attribute if it equals calculated_score.
    """
    fields=['calculated_score']
    if obj.calculated_score == obj.score:
        obj.score = score
        fields.append('score')
    obj.calculated_score = score
    obj.save(update_fields=fields)


def _save_rank(obj, rank):
    """Store a calculated rank without replacing an explicit override."""
    obj.calculated_rank = rank
    obj.save(update_fields=['calculated_rank'])


def power_str(power, player):
    """
    Returns a string identifying a GreatPower in a Game, and its player if known.

    player may be None (e.g. if powers haven't yet been assigned).
    """
    if player is None:
        return _(power.name)
    return _('%(player)s (%(power)s)') % {'player': player,
                                          'power': _(power.abbreviation)}


class RoundScoringSystem(ABC):
    """
    A scoring system for a Round.

    Provides a method to calculate a score for each player of one round.
    """
    MAX_NAME_LENGTH=40
    name = u''

    @abstractmethod
    def scores(self, game_players):
        """
        Returns a dict, indexed by player key, of scores.

        game_players is a QuerySet of GamePlayers.
        """
        raise NotImplementedError

    def __str__(self):
        ret = self.name
        return ret


class RScoringBest(RoundScoringSystem):
    """
    Take the best of any game scores for that round.

    non_player_score is the points that players get for sitting out a round.
    if non_player_score_once is set, non_player_score can only be scored
     once per player, regardless of the number of rounds they sit out.
    """
    def __init__(self):
        self.name = _(u'Best game counts')

    def scores(self, game_players):
        """
        Returns a dict, indexed by player key, of scores.

        If any player played multiple games, take the best game score and flag the rest as dropped.
        Otherwise, just take their game score.
        game_players is a QuerySet of GamePlayers.

        Also updates score_dropped for all the GamePlayers examined.
        """
        retval = {}
        changed_gps = []
        player_games = defaultdict(list)
        for gp in game_players.select_related('player'):
            player_games[gp.player].append(gp)

        for player, games in player_games.items():
            best = None
            for gp in games:
                if best is None:
                    best = gp
                elif gp.score > best.score:
                    if best.score_dropped is not True:
                        best.score_dropped = True
                        changed_gps.append(best)
                    best = gp
                else:
                    if gp.score_dropped is not True:
                        gp.score_dropped = True
                        changed_gps.append(gp)

            if best.score_dropped is not False:
                best.score_dropped = False
                changed_gps.append(best)
            retval[player] = best.score

        if changed_gps:
            GamePlayer.objects.bulk_update(changed_gps, ['score_dropped'])
        return retval


class RScoringAll(RoundScoringSystem):
    """
    Total all the Player's game scores for that round.
    """
    def __init__(self):
        self.name = _(u'Add all game scores')

    def scores(self, game_players):
        """
        Returns a dict, indexed by player key, of scores.

        If any player played multiple games, sum all game scores.
        Otherwise, just take their game score.
        game_players is a QuerySet of GamePlayers.
        """
        retval = defaultdict(float)
        for gp in game_players.select_related('player'):
            retval[gp.player] += gp.score
        return dict(retval)


# All the round scoring systems we support
R_SCORING_SYSTEMS = [
    RScoringBest(),
    RScoringAll(),
]


class TournamentScoringSystem(ABC):
    """
    A scoring system for a Tournament.

    Provides a method to calculate a score for each player of tournament.
    """
    MAX_NAME_LENGTH = 80
    name = u''

    @abstractmethod
    def scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores

        Returns the tournament scores. Where Games and Rounds are complete,
        this is the final score. Where Games and Rounds are still in progress,
        this is the "if all games finished now" scores.
        """
        raise NotImplementedError

    @property
    @abstractmethod
    def uses_round_scores(self):
        """
        True if the scoring system combines Round scores, False if it uses Game scores directly.
        """
        raise NotImplementedError

    def __str__(self):
        ret = self.name
        return ret


class TScoringSumRounds(TournamentScoringSystem):
    """
    Just add up the best N round scores.
    """
    def __init__(self, name, scored_rounds):
        if name:
            self.name = name
        else:
            self.name = _('Sum best %(number)d rounds') % {'number': scored_rounds}
        self.scored_rounds = scored_rounds

    uses_round_scores = True

    def scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores

        If a player played more than N rounds, sum the best N round scores and flag the rest as dropped.
        Otherwise, sum all their round scores.

        Also updates score_dropped for all the RoundPlayers examined.
        """
        t_scores = {}
        changed_rps = []
        player_rounds = defaultdict(list)
        for rp in round_players.select_related('player'):
            player_rounds[rp.player].append(rp)

        for player, rps in player_rounds.items():
            rps.sort(key=lambda rp: rp.score, reverse=True)
            t_scores[player] = 0.0
            for n, rp in enumerate(rps):
                dropped = n >= self.scored_rounds
                if not dropped:
                    t_scores[player] += rp.score
                if rp.score_dropped != dropped:
                    rp.score_dropped = dropped
                    changed_rps.append(rp)

        if changed_rps:
            RoundPlayer.objects.bulk_update(changed_rps, ['score_dropped'])
        return t_scores


class TScoringWDC2025(TournamentScoringSystem):
    """
    Scoring for WDC 2025

    Sum best 2 of the first three round scores plus the 4th round score.
    Top 21 after the first three rounds get 50% bonus of their 4th round score.
    """
    def __init__(self):
        self.name = _('WDC 2025')

    uses_round_scores = True

    def _early_scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores

        No round four RoundPlayers should be passed in.
        Just calculates the sum of the best two round scores.
        """
        t_scores = {}
        changed_rps = []
        player_rounds = defaultdict(list)
        for rp in round_players.select_related('player'):
            player_rounds[rp.player].append(rp)

        for player, rps in player_rounds.items():
            rps.sort(key=lambda rp: rp.score, reverse=True)
            t_scores[player] = 0.0
            for n, rp in enumerate(rps):
                dropped = n >= 2
                if not dropped:
                    t_scores[player] += rp.score
                if rp.score_dropped != dropped:
                    rp.score_dropped = dropped
                    changed_rps.append(rp)

        if changed_rps:
            RoundPlayer.objects.bulk_update(changed_rps, ['score_dropped'])
        return t_scores

    def _top21(self, scores, tournament):
        """
        Sort the scores, handling ties.

        Takes a dict, indexed by player, of scores.
        Returns a list of the top 21 players.
        If there are ties, tiebreakers are:
        - Higher single game score
        - Higher score where the tied players went head to head (still TODO)
        - Total number of SCs
        - Higher score in dropped round
        """
        # Convert to an ordered list of (player, score) tuples
        tuples = list(scores.items())
        tuples.sort(reverse=True, key=itemgetter(1))
        # If player 21 has a higher score than player 22, we're done
        player21_score = tuples[20][1]
        if player21_score > tuples[21][1]:
            return [p for p, s in tuples][:21]
        # Count the number of player with a score higher than the tied score
        num = sum(s > player21_score for p, s in tuples)
        tied_needed = 21 - num
        # They all make the cut
        retval = [p for p, s in tuples][:num]
        round_four = tournament.round_numbered(4)
        # For each player with the same score as player 21, get all their games in first three rounds
        tied_gps = {}
        for p in (p for p, s in tuples if s == player21_score):
            tied_gps[p] = []
            for gp in p.gameplayer_set.filter(game__the_round__tournament=tournament).exclude(game__the_round=round_four).order_by('-score'):
                tied_gps[p].append(gp)
        # Keep going until we have enough of the tied players
        while tied_needed > 0:
            high_score = 0.0
            for p, gps in tied_gps.items():
                if gps[0].score > high_score:
                    high_score = gps[0].score
            # How many players have that score?
            high_scorers = []
            for p, gps in tied_gps.items():
                if gps[0].score == high_score:
                    high_scorers.append(p)
            if len(high_scorers) <= tied_needed:
                # All in high_scorers make the cut
                for p in high_scorers:
                    retval.append(p)
                    del tied_gps[p]
                    tied_needed -= 1
            else:
                # All not in high_scorers don't make the cut
                for p, gps in tied_gps.items():
                    if gps[0].score < high_score:
                        del tied_gps[p]
                # Higher score in games played together
                # Find any games with more than one of the tied players
                # TODO
                pass
                # Total SCs in scored games for tied players
                total_scs = {}
                for p, gps in tied_gps.items():
                    total_scs[p] = sum(gp.final_sc_count() for gp in gps[:2] if gp.power)
                best_scs = max(total_scs.values())
                if countOf(total_scs.values(), best_scs) <= tied_needed:
                    # All with best_scs make the cut
                    for p, scs in total_scs.items():
                        if scs == best_scs:
                            retval.append(p)
                            del tied_gps[p]
                            tied_needed -= 1
                else:
                    # All with fewer total SCs don't make the cut
                    for p, scs in total_scs.items():
                        if scs < best_scs:
                            del tied_gps[p]
                    # Higher score in dropped round
                    dropped_scores = {}
                    for p, gps in tied_gps.items():
                        try:
                            dropped_scores[p] = gps[2].score
                        except IndexError:
                            dropped_scores[p] = 0.0
                    best_dropped_score = max(dropped_scores.values())
                    if countOf(dropped_scores.values(), best_dropped_score) <= tied_needed:
                        # All with that dropped score make the cut
                        for p, score in dropped_scores.items():
                            if score == best_dropped_score:
                                retval.append(p)
                                del tied_gps[p]
                                tied_needed -= 1
                    else:
                        # All with lower dropped scores don't make the cut
                        for p, score in dropped_scores.items():
                            if score < best_dropped_score:
                                del tied_gps[p]
                        # If we still have a tie, pick a single player at random to make the cut
                        # TODO supposed to be distance from home
                        p = random.choice(list(tied_gps.keys()))
                        retval.append(p)
                        del tied_gps[p]
                        tied_needed -= 1
        return retval

    def scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores

        Sum best 2 of the first three round scores plus the 4th round score.
        Top 21 after the first three rounds get 50% bonus of their 4th round score.

        Also updates score_dropped for all the RoundPlayers examined.
        """
        t_scores = {}
        if len(round_players) == 0:
            return t_scores
        # Because we dynamically figure out the top 21, we must always calculate every
        # player's score for rounds 1-3
        tournament = round_players.first().the_round.tournament
        all_round_players = RoundPlayer.objects.filter(the_round__tournament=tournament)
        # calculate the pre-round-four scores
        round_four = tournament.round_numbered(4)
        early_scores = self._early_scores(all_round_players.exclude(the_round=round_four))
        # If there are no round four scores included, we're done
        if not round_players.filter(the_round=round_four).exists():
            # filter to just round_players
            for p in Player.objects.filter(roundplayer__in=round_players).distinct():
                t_scores[p] = early_scores[p]
            return t_scores
        # find the top 21 players going into round 4
        top21 = self._top21(early_scores, tournament)
        round_four_rps = round_players.filter(the_round=round_four)
        for p in Player.objects.filter(roundplayer__in=round_players).distinct():
            t_scores[p] = early_scores.get(p, 0.0)
            try:
                round_four_score = round_four_rps.get(player=p).score
            except RoundPlayer.DoesNotExist:
                # No round four score to add
                round_four_score = 0.0
            if p in top21:
                t_scores[p] += round_four_score * 1.5
            else:
                t_scores[p] += round_four_score
        return t_scores


class TScoringAverageGames(TournamentScoringSystem):
    """
    Sum all Game scores and divide by the number of games plus an optional offset.
    """
    def __init__(self, name, offset=0):
        self.name = name
        self.offset = offset

    uses_round_scores = False

    def scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores
        """
        t_scores = {}
        # for each player who played any of the specified rounds
        for p in Player.objects.filter(roundplayer__in=round_players).distinct():
            # All the scores to consider. Dict, keyed by rp or gp, of scores
            player_scores = []
            # Find just the rounds they played
            rps = round_players.filter(player=p)
            rounds = []
            for rp in rps:
                rounds.append(rp.the_round)
                # Treat sitting-out bonuses as pseudo-games
                if rp.score != 0.0:
                    player_scores.append(rp.score)
            for gp in GamePlayer.objects.filter(player=p,
                                                game__the_round__in=rounds):
                player_scores.append(gp.score)
            t_scores[p] = 0
            # Sum all the game (and pseudo-game) scores
            total = sum(player_scores)
            # And divide by the count plus offset
            t_scores[p] = total / (len(player_scores) + self.offset)
        return t_scores


class TScoringSumGames(TournamentScoringSystem):
    """
    Just add up the best N Game scores regardless of the round(s) in which they were played.

    Optionally if a player played more than that number of Games, add the average of the scores
    of the remaining Games, multiplied by some factor (residual_multiplier). When
    residual_multiplier is non-zero, residual_count can be set to limit the number of scores
    that get included.
    When residual_multiplier is non-zero, residual_count is set, and residual_multiplier_2 is set,
    residual_multiplier is used if the player played more than scored_games and up to
    (scored_games + residual_count) and residual_multiplier_2 is used if the player played more
    than (scored_games + residual_count).
    In this case, GamePlayer.score is used directly and any (non-zero) RoundPlayer.scores are
    treated as "pseudo Game scores" due to sitting-out bonuses.
    """
    def __init__(self,
                 name,
                 scored_games,
                 residual_multiplier=0.0,
                 residual_count=None,
                 residual_multiplier_2=0.0):
        self.name = name
        self.scored_games = scored_games
        self.residual_multiplier = residual_multiplier
        self.residual_count = residual_count
        self.residual_multiplier_2 = residual_multiplier_2
        # Residual count is only meaningful with non-zero residual_multiplier
        if residual_count and (residual_multiplier == 0.0):
            raise ValueError("non-None residual_count with zero residual_multiplier")
        # Residual count 2 is only menaningful with residual_count
        if (residual_count is None) and (residual_multiplier_2 != 0.0):
            raise ValueError("None residual_count with non-zero residual_multiplier")

    uses_round_scores = False

    def scores(self, round_players):
        """
        Returns a dict, indexed by player key, of tournament scores

        If a player played fewer than N or exactly N games, sum all their game scores.
        Otherwise, sum their best N game scores and add the average of the remainder
        multiplied by self.residual_multiplier.
        If they have any non-zero round scores, count those as pseudo-games.

        Also updates score_dropped for all the GamePlayers and RoundPlayers examined.
        """
        t_scores = {}
        changed_rps = {}
        changed_gps = {}

        def mark_score_obj(score_obj, dropped):
            if score_obj.score_dropped != dropped:
                score_obj.score_dropped = dropped
                if isinstance(score_obj, GamePlayer):
                    changed_gps[score_obj.pk] = score_obj
                else:
                    changed_rps[score_obj.pk] = score_obj

        def flag_included_score(score_obj, roundplayer_by_round_id):
            # score_obj can be either a GamePlayer or a RoundPlayer pseudo-game
            if isinstance(score_obj, GamePlayer):
                rp = roundplayer_by_round_id.get(score_obj.game.the_round_id)
                if rp is not None:
                    mark_score_obj(rp, False)
            else:
                mark_score_obj(score_obj, False)

        # for each player who played any of the specified rounds
        for p in Player.objects.filter(roundplayer__in=round_players).distinct():
            # All the scores to consider. Dict, keyed by score_obj (GamePlayer or RoundPlayer), of scores
            player_scores = {}
            # Find just the rounds they played
            rps = list(round_players.filter(player=p).select_related('the_round'))
            roundplayer_by_round_id = {rp.the_round_id: rp for rp in rps}
            rounds = []
            for rp in rps:
                if self.residual_multiplier == 0.0:
                    # Assume the round score is dropped unless we find out otherwise
                    mark_score_obj(rp, True)
                rounds.append(rp.the_round)

            gps = list(GamePlayer.objects.filter(player=p,
                                                 game__the_round__in=rounds).select_related('game__the_round'))
            gp_round_ids = {gp.game.the_round_id for gp in gps}

            for rp in rps:
                # Treat sitting-out bonuses as pseudo-games
                if rp.score != 0.0:
                    if rp.the_round_id in gp_round_ids:
                        # Something has gone wrong - player has a sitting out bonus but they played
                        print(f'{rp} has GamePlayers but also a score of {rp.score}')
                    else:
                        player_scores[rp] = rp.score

            for gp in gps:
                player_scores[gp] = gp.score

            t_scores[p] = 0
            if len(player_scores) <= self.scored_games:
                # All games/pseudo-games count for this player
                for score_obj, score in player_scores.items():
                    t_scores[p] += score
                    flag_included_score(score_obj, roundplayer_by_round_id)
            else:
                # Convert player_scores to a list of (score_obj, score) tuples, ordered by score
                player_scores = sorted(player_scores.items(),
                                       key=itemgetter(1))
                # Add up the best N Game scores and flag those scores as not dropped
                for _ in range(self.scored_games):
                    score_obj, score = player_scores.pop()
                    t_scores[p] += score
                    flag_included_score(score_obj, roundplayer_by_round_id)
                    if self.residual_multiplier == 0.0:
                        # It's possible that a player's score for a Game in-progress
                        # has dropped below an earlier score that was previously dropped
                        # so we have to explicitly flag this score as not dropped
                        mark_score_obj(score_obj, False)
                if (self.residual_multiplier_2 != 0.0) and len(player_scores):
                    # Add each remaining score with the appropriate multipler
                    if len(player_scores) > self.residual_count:
                        for score_obj, score in player_scores:
                            t_scores[p] += score * self.residual_multiplier_2
                            flag_included_score(score_obj, roundplayer_by_round_id)
                    else:
                        for score_obj, score in player_scores:
                            t_scores[p] += score * self.residual_multiplier
                            flag_included_score(score_obj, roundplayer_by_round_id)
                    # We've used all the player_scores
                    player_scores = []
                elif (self.residual_multiplier != 0.0) and len(player_scores):
                    if self.residual_count:
                        # Remove any remaining scores that don't contribute
                        while self.residual_count < len(player_scores):
                            player_scores.pop(0)
                    # How much does each additional score contribute ?
                    bonus_factor = self.residual_multiplier / len(player_scores)
                # Then go through any remaining Game scores
                for score_obj, score in player_scores:
                    if self.residual_multiplier == 0.0:
                        # This score doesn't contribute
                        mark_score_obj(score_obj, True)
                    else:
                        t_scores[p] += score * bonus_factor
                        flag_included_score(score_obj, roundplayer_by_round_id)

        if changed_gps:
            GamePlayer.objects.bulk_update(changed_gps.values(), ['score_dropped'])
        if changed_rps:
            RoundPlayer.objects.bulk_update(changed_rps.values(), ['score_dropped'])
        return t_scores


# All the tournament scoring systems we support
T_SCORING_SYSTEMS = [
    TScoringAverageGames('Sum games, divide by count + 10', 10),
    TScoringSumRounds(_('Sum all round scores'), sys.maxsize),
    TScoringSumRounds(None, 2),
    TScoringSumRounds(None, 3),
    TScoringSumRounds(None, 4),
    TScoringSumRounds(None, 5),
    TScoringSumGames(_('Sum best 3 games in any rounds'), 3),
    TScoringSumGames(_('Sum best 4 games in any rounds'), 4),
    TScoringSumGames(_('Sum best 5 games in any rounds'), 5),
    TScoringSumGames(_('Best single game result'), 1),
    TScoringSumGames(_('Sum best 2 games plus half the average of the rest'), 2, residual_multiplier=0.5),
    TScoringSumGames(_('Sum best 2 games plus half the third best'), 2, residual_multiplier=0.5, residual_count=1),
    TScoringSumGames(_('Sum best 3 games plus half the fourth best'), 3, residual_multiplier=0.5, residual_count=1),
    TScoringSumGames(_('Sum best 2 games plus either 1/2 the 3rd or 1/3 the sum of the 3rd and 4th'),
                     2, residual_multiplier=0.5, residual_count=1, residual_multiplier_2=1/3),
    TScoringWDC2025(),
]


# Special "name" used to not calculate scores
# Used for Round scoring when rounds are irrelevant
NO_SCORING_SYSTEM_STR = _("None")


def find_scoring_system(name, the_list):
    """
    Searches through the_list for a scoring system with the specified name.

    Returns the ScoringSystem object.
    Can raise InvalidScoringSystem.
    """
    if name == NO_SCORING_SYSTEM_STR:
        return None
    for s in the_list:
        # There shouldn't be any abstract systems in here, but just in case...
        if (s.name == name) and not inspect.isabstract(s):
            return s
    raise InvalidScoringSystem(name)


def find_game_scoring_system(name):
    """
    Searches for a scoring system with the given name.

    Returns the GameScoringSystem object.
    Can raise InvalidScoringSystem.
    """
    return find_scoring_system(name, G_SCORING_SYSTEMS)


def find_round_scoring_system(name):
    """
    Searches for a scoring system with the given name.

    Returns the RoundScoringSystem object.
    Can raise InvalidScoringSystem.
    """
    return find_scoring_system(name, R_SCORING_SYSTEMS)


def find_tournament_scoring_system(name):
    """
    Searches for a scoring system with the given name.

    Returns the TournamentScoringSystem object.
    Can raise InvalidScoringSystem.
    """
    return find_scoring_system(name, T_SCORING_SYSTEMS)


def get_scoring_systems(systems, include_none=False):
    """
    Convert a list of scoring systems to a list of choices.

    Returns a list of two-tuples, suitable for use in a
    Django CharField.choices parameter.
    """
    sys_list = []
    if include_none:
        sys_list.append((NO_SCORING_SYSTEM_STR, NO_SCORING_SYSTEM_STR))
    sys_list += sorted([(s.name, s.name) for s in systems if not inspect.isabstract(s)])
    return sys_list


def scoring_systems_are_compatible(round_scoring_system_name, tournament_scoring_system_name):
    """
    Are the specified systems compatible?

    Finds the corresponding scoring system objects.
    TScoringSumGames is only compatible with a Round scoring system of None, and vice-versa.
    Other Tournament scoring systems are not compatible with a Round scoring system of None.
    """
    tss = find_tournament_scoring_system(tournament_scoring_system_name)
    rss = find_round_scoring_system(round_scoring_system_name)
    if tss.uses_round_scores:
        return rss is not None
    return rss is None


def add_ranks(to_scores, start=1):
    """
    Takes a dict of scores, returns a dict of (rank, score) 2-tuples

    highest score is given the rank specified in the start parameter
    """
    result = {}
    last_score = None
    for i, (k, score) in enumerate(sorted([(k, score) for k, score in to_scores.items()],
                                          key=itemgetter(1),
                                          reverse=True),
                                   start=start):
        if score != last_score:
            place, last_score = i, score
        result[k] = (place, score)
    return result


def validate_weight(value):
    """
    No longer used. Retained for migrations.
    """
    raise AssertionError("This function should no longer be used")


def validate_no_newlines(value):
    """
    Prohibit newline characters to prevent email header injection.
    """
    if '\n' in value or '\r' in value:
        raise ValidationError(_(u'This field cannot contain newline characters.'))


def validate_game_name(value):
    """
    Checks for a valid Game name

    Game names cannot contain spaces or '/' because they are used in URLs.
    """
    VALID_CHARS = set(string.ascii_letters + string.digits + "-._~:[]@!$'()*,;%=")
    if not set(value) <= VALID_CHARS:
        raise ValidationError(_(u'Game names cannot contain "%(chars)s"'),
                              params={'chars': ''.join(set(value) - VALID_CHARS)})


def validate_vote_count(value):
    """
    Checks for a valid vote count
    """
    if (value < 0) or (value > GreatPower.objects.count()):
        raise ValidationError(_('%(value)d is not a valid vote count'),
                              params={'value': value})


def validate_bid(value):
    """
    No longer used. Retained for migrations.
    """
    raise AssertionError("This function should no longer be used")


def validate_tournament_scoring_system(value):
    """
    Validator for Tournament.tournament_scoring_system
    """
    try:
        find_tournament_scoring_system(value)
    except InvalidScoringSystem:
        raise ValidationError(_("%{value} is not a valid tournament scoring system"),
                              params={'value': value})


def validate_round_scoring_system(value):
    """
    Validator for Tournament.round_scoring_system
    """
    try:
        find_round_scoring_system(value)
    except InvalidScoringSystem:
        raise ValidationError(_("%{value} is not a valid round scoring system"),
                              params={'value': value})


def validate_game_scoring_system(value):
    """
    Validator for Round.scoring_system.
    """
    try:
        find_game_scoring_system(value)
    except InvalidScoringSystem:
        raise ValidationError(_("%{value} is not a valid game scoring system"),
                              params={'value': value})


def game_image_location(instance, filename):
    """
    Function that determines where to store the file.
    """
    # We expect instance to be a GameImage
    game = instance.game
    tournament = game.the_round.tournament
    return Path('games', tournament.name, str(tournament.start_date), game.name, filename)


class Award(models.Model):
    """
    An award for some notable achievement at a Tournament
    """

    MAX_NAME_LENGTH = 40
    MAX_DESCRIPTION_LENGTH = 200

    name = models.CharField(max_length=MAX_NAME_LENGTH,
                            unique=True,
                            verbose_name=gettext_lazy('name'))
    description = models.CharField(max_length=MAX_DESCRIPTION_LENGTH,
                                   verbose_name=gettext_lazy('description'))
    power = models.ForeignKey(GreatPower,
                              blank=True,
                              null=True,
                              on_delete=models.CASCADE,
                              help_text=gettext_lazy(u'Set if this award is associated with a specific power (e.g. "Best Italy")'),
                              verbose_name=gettext_lazy('power'))

    class Meta:
        ordering = ['name']
        verbose_name = gettext_lazy('award')
        verbose_name_plural = gettext_lazy('awards')

    def __str__(self):
        return _(f'{self.name}')


class TournamentAward(models.Model):
    """An Award that may be given out at a particular Tournament."""

    tournament = models.ForeignKey('Tournament',
                                   on_delete=models.CASCADE,
                                   verbose_name=gettext_lazy('tournament'))
    award = models.ForeignKey(Award,
                              on_delete=models.CASCADE,
                              verbose_name=gettext_lazy('award'))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tournament', 'award'],
                                    name='unique_tournament_award'),
        ]
        verbose_name = gettext_lazy('tournament award')
        verbose_name_plural = gettext_lazy('tournament awards')

    def __str__(self):
        return _('%(award)s at %(tournament)s') % {'award': self.award,
                                                   'tournament': self.tournament}


class AwardRecipient(models.Model):
    """A TournamentPlayer who received a particular TournamentAward."""

    tournament_award = models.ForeignKey(TournamentAward,
                                         on_delete=models.CASCADE,
                                         verbose_name=gettext_lazy('tournament award'))
    tournament_player = models.ForeignKey('TournamentPlayer',
                                          on_delete=models.CASCADE,
                                          verbose_name=gettext_lazy('tournament player'))
    game = models.ForeignKey('Game',
                             blank=True,
                             null=True,
                             on_delete=models.SET_NULL,
                             help_text=gettext_lazy(u'Set if this award is for something that happened in a specific Game'),
                             verbose_name=gettext_lazy('game'))

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['tournament_award', 'tournament_player'],
                                    name='unique_award_recipient'),
        ]
        verbose_name = gettext_lazy('award recipient')
        verbose_name_plural = gettext_lazy('award recipients')

    def __str__(self):
        return _('%(player)s won %(award)s') % {'player': self.tournament_player,
                                                'award': self.tournament_award}

    def clean(self):
        if self.tournament_player_id and self.tournament_award_id:
            if self.tournament_player.tournament_id != self.tournament_award.tournament_id:
                raise ValidationError(_('The TournamentPlayer and TournamentAward must be for the same Tournament'))
        if self.game_id and self.tournament_award_id:
            if self.game.the_round.tournament_id != self.tournament_award.tournament_id:
                raise ValidationError(_('The Game and TournamentAward must be for the same Tournament'))
            if self.tournament_player_id:
                if not GamePlayer.objects.filter(game=self.game,
                                                 player=self.tournament_player.player).exists():
                    raise ValidationError(_('This player did not play in that game'))
                if self.tournament_award.award.power_id:
                    if not GamePlayer.objects.filter(game=self.game,
                                                     player=self.tournament_player.player,
                                                     power=self.tournament_award.award.power).exists():
                        raise ValidationError(_('This player did not play that Great Power in that game'))

    @property
    def is_shared(self):
        """Whether this TournamentAward has more than one AwardRecipient."""
        return self.tournament_award.awardrecipient_set.count() > 1


class Tournament(models.Model):
    """
    A Diplomacy tournament
    """
    # Flag value to use for players who are excluded from the rankings
    # Value picked so we can use a PositiveSmallIntegerField
    UNRANKED = 32767

    MAX_NAME_LENGTH = 60

    def is_league(self):
        """Return whether this event looks like a league rather than a tournament."""
        return (self.end_date - self.start_date).days > 30 or self.round_set.count() > 7

    name = models.CharField(max_length=MAX_NAME_LENGTH,
                            validators=[validate_no_newlines],
                            help_text=gettext_lazy('Year will be appended based on start date'),
                            verbose_name=gettext_lazy('name'))
    start_date = models.DateField(verbose_name=gettext_lazy('start date'))
    end_date = models.DateField(verbose_name=gettext_lazy('end date'))
    location = models.CharField(max_length=300,
                                blank=True,
                                verbose_name=gettext_lazy('location'))
    # How do we combine round scores to get an overall player tournament score ?
    # This is the name of a TournamentScoringSystem object
    tournament_scoring_system = models.CharField(validators=[validate_tournament_scoring_system],
                                                 max_length=TournamentScoringSystem.MAX_NAME_LENGTH,
                                                 choices=get_scoring_systems(T_SCORING_SYSTEMS),
                                                 help_text=gettext_lazy(u'How to combine round or game scores into a tournament score'),
                                                 verbose_name=gettext_lazy('tournament scoring system'))
    handicaps = models.BooleanField(default=False,
                                    help_text=gettext_lazy('Check to give each TournamentPlayer a predetermined score bonus'),
                                    verbose_name=gettext_lazy('handicaps'))
    # How do we combine game scores to get an overall player score for a round ?
    # This is the name of a RoundScoringSystem object
    round_scoring_system = models.CharField(validators=[validate_round_scoring_system],
                                            max_length=RoundScoringSystem.MAX_NAME_LENGTH,
                                            choices=get_scoring_systems(R_SCORING_SYSTEMS, include_none=True),
                                            help_text=gettext_lazy(u'How to combine game scores into a round score'),
                                            verbose_name=gettext_lazy('round scoring system'))
    non_player_round_score = models.FloatField(default=0.0,
                                               help_text=gettext_lazy('If a Player volunteers to sit out a round, what score do they get?'),
                                               verbose_name=gettext_lazy('non player round score'))
    # Default of False here becaue it's less work and doesn't matter if non_player_round_score is the default value
    non_player_round_score_once = models.BooleanField(default=False,
                                                      help_text=gettext_lazy('Can a player only get the sitting out score for one round?'),
                                                      verbose_name=gettext_lazy('non player round score once'))
    scoring_visibility = models.CharField(max_length=1,
                                          choices=ScoringVisibility.choices,
                                          default=ScoringVisibility.CURRENT,
                                          help_text=gettext_lazy('Which scores to show'),
                                          verbose_name=gettext_lazy('scoring visibility'))
    draw_secrecy = models.CharField(max_length=1,
                                    verbose_name=gettext_lazy(u'What players are told about failed draw votes'),
                                    choices=DrawSecrecy.choices,
                                    default=DrawSecrecy.SECRET)
    is_finished = models.BooleanField(default=False,
                                      verbose_name=gettext_lazy('is finished'))
    is_published = models.BooleanField(default=False,
                                       help_text=gettext_lazy(u'Whether the tournament is visible to all site visitors'),
                                       verbose_name=gettext_lazy('is published'))
    managers = models.ManyToManyField(User,
                                      help_text=gettext_lazy(u'Which users can modify the tournament,<br> and see it while it is unpublished.<br>'),
                                      verbose_name=gettext_lazy('managers'))
    wdd_tournament_id = models.PositiveIntegerField(validators=[validate_wdd_tournament_id],
                                                    verbose_name=gettext_lazy("This tournament's id in the WDD"),
                                                    blank=True,
                                                    null=True,
                                                    help_text=gettext_lazy('Add this after the tournament is complete and results have been uploaded to the WDD'))
    wdr_tournament_id = models.PositiveIntegerField(validators=[validate_wdr_tournament_id],
                                                    verbose_name=gettext_lazy("This tournament's id in the WDR"),
                                                    blank=True,
                                                    null=True,
                                                    help_text=gettext_lazy('Add this after the tournament is complete and results have been uploaded to the WDR'))
    seed_games = models.BooleanField(default=True,
                                     help_text=gettext_lazy('Check to let the software seed players to games'),
                                     verbose_name=gettext_lazy('seed games'))
    power_assignment = models.CharField(max_length=1,
                                        verbose_name=gettext_lazy('How powers are assigned'),
                                        choices=PowerAssignMethods.choices,
                                        default=PowerAssignMethods.AUTO)
    editable = models.BooleanField(default=True,
                                   help_text=gettext_lazy('Uncheck to disallow any further changes to the tournament'),
                                   verbose_name=gettext_lazy('editable'))
    best_country_criterion = models.CharField(max_length=1,
                                              verbose_name=gettext_lazy(u'How Best Country awards are determined'),
                                              choices=BestCountryCriteria.choices,
                                              default=BestCountryCriteria.SCORE)
    format = models.CharField(max_length=1,
                              choices=Formats.choices,
                              default=Formats.FTF,
                              verbose_name=gettext_lazy('format'))
    no_email = models.BooleanField(default=False,
                                   help_text=gettext_lazy('Check to only generate email to tournament managers'),
                                   verbose_name=gettext_lazy('no email'))
    delay_game_url_publication = models.BooleanField(default=False,
                                                     verbose_name=gettext_lazy('Delay publishing game URL'),
                                                     help_text=gettext_lazy('Check to keep game URL secret until after the tournament completes'))
    discord_url = models.URLField(verbose_name=gettext_lazy('Discord webhook URL'),
                                  blank=True,
                                  help_text=gettext_lazy('Board calls will be posted here'))
    team_size = models.PositiveSmallIntegerField(blank=True,
                                                 null=True,
                                                 validators=[MinValueValidator(2)],
                                                 help_text=gettext_lazy('If there are teams, number of players per team'),
                                                 verbose_name=gettext_lazy('team size'))
    num_games_in_team_score = models.PositiveSmallIntegerField(blank=True,
                                                               null=True,
                                                               validators=[MinValueValidator(1)],
                                                               help_text=gettext_lazy('The number of team round game scores that contribute. If the team has more, the lowest will be dropped. Blank means "all"'),
                                                               verbose_name=gettext_lazy('num games in team score'))
    default_game_set = models.ForeignKey(GameSet,
                                         on_delete=models.PROTECT,
                                         null=True,
                                         blank=True,
                                         help_text=gettext_lazy('Default GameSet used when seeding games for rounds'),
                                         verbose_name=gettext_lazy('default game set'))

    class Meta:
        ordering = ['-start_date']
        constraints = [
            models.CheckConstraint(check=Q(draw_secrecy__in=DrawSecrecy.values),
                                   name='%(class)s_draw_secrecy_valid'),
            models.CheckConstraint(check=Q(power_assignment__in=PowerAssignMethods.values),
                                   name='%(class)s_power_assignment_valid'),
            models.CheckConstraint(check=Q(best_country_criterion__in=BestCountryCriteria.values),
                                   name='%(class)s_best_country_criterion_valid'),
            models.CheckConstraint(check=Q(format__in=Formats.values),
                                   name='%(class)s_format_valid'),
            models.CheckConstraint(check=Q(scoring_visibility__in=ScoringVisibility.values),
                                   name='%(class)s_scoring_visibility_valid'),
            models.CheckConstraint(check=Q(end_date__gte=F('start_date')),
                                   name='%(class)s_starts_before_end'),
            models.CheckConstraint(check=Q(team_size__isnull=False) | Q(num_games_in_team_score__isnull=True),
                                   name='%(class)s_team_scoring_set_only_if_team_size_set'),
            models.UniqueConstraint(fields=['name', 'start_date'],
                                    name='unique_name_date'),
        ]
        verbose_name = gettext_lazy('tournament')
        verbose_name_plural = gettext_lazy('tournaments')

    def __str__(self):
        return f'{self.name} {self.start_date.year}'

    @property
    def show_current_scores(self):
        """Whether "if all games ended now" scores are shown"""
        # With SECRET, only managers see any scores, and they want the latest
        return self.scoring_visibility != ScoringVisibility.LAST_ROUND

    @property
    def scores_are_public(self):
        """Whether the scoring systems, scores, and ranks are visible to everyone"""
        return self.scoring_visibility != ScoringVisibility.SECRET

    def scores_visible_to(self, user):
        """Whether the user can see the scoring systems, scores, and ranks"""
        return self.scores_are_public or self.can_be_managed_by(user)

    def save(self, *args, **kwargs):
        """
        Save the object to the database.

        If round_scoring_system may have changed, updates score attributes of any RoundPlayers
        If tournament_scoring_system or handicap may have changed, updates score attributes of any TournamentPlayers.
        """
        super().save(*args, **kwargs)

        if ('update_fields' not in kwargs) or any(field in kwargs['update_fields'] for field in ['round_scoring_system',
                                                                                                 'non_player_round_score',
                                                                                                 'non_player_round_score_once']):
            # Change may affect the scoring
            try:
                validate_round_scoring_system(self.round_scoring_system)
            except ValidationError:
                pass
            else:
                # Update all round scores. This will also call self.update_scores()
                for r in self.round_set.order_by():
                    r.update_scores()
        if ('update_fields' not in kwargs) or any(field in kwargs['update_fields'] for field in ['tournament_scoring_system',
                                                                                                 'handicap']):
            # Change may affect the scoring
            try:
                validate_tournament_scoring_system(self.tournament_scoring_system)
            except ValidationError:
                pass
            else:
                self.update_scores()

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('tournament_detail', args=[str(self.id)])

    def clean(self):
        """
        Validate the object.

        round_scoring_system and tournament_scoring_system are compatible.
        Powers can only be assigned at the board if the software seeds the games.
        """
        if not self.seed_games:
            if self.power_assignment == PowerAssignMethods.AT_BOARD:
                raise ValidationError({'power_assignment': _('Assigning powers at the board is not supported unless games are seeded')})
            if self.pk and Pool.objects.filter(the_round__tournament=self,
                                               power_assignment=PowerAssignMethods.AT_BOARD).exists():
                raise ValidationError({'seed_games': _('One or more pools assign powers at the board, which is not supported unless games are seeded')})
        if (not self.round_scoring_system) or (not self.tournament_scoring_system):
            # Required-field/blank handling is done by field validation.
            return

        try:
            compatible = scoring_systems_are_compatible(self.round_scoring_system,
                                                        self.tournament_scoring_system)
        except InvalidScoringSystem:
            # Invalid values are reported by field/form validation.
            return

        if not compatible:
            # Attach this to both fields so forms can highlight each one.
            raise ValidationError({
                'round_scoring_system': ValidationError(
                    _('The round and tournament scoring systems are not compatible'),
                    code='incompatible_scoring_systems',
                    params={'round_scoring_system': self.round_scoring_system,
                            'tournament_scoring_system': self.tournament_scoring_system}
                ),
                'tournament_scoring_system': ValidationError(
                    _('The round and tournament scoring systems are not compatible'),
                    code='incompatible_scoring_systems',
                    params={'round_scoring_system': self.round_scoring_system,
                            'tournament_scoring_system': self.tournament_scoring_system}
                ),
            })

    def can_be_changed_by(self, user):
        """
        Returns False if the specified user is not allowed to modify the Tournament

        This method only checks self.managers and self.editable. It is up to
        the caller to check permissions, etc.
        """
        return self.can_be_managed_by(user) and self.editable

    def can_be_managed_by(self, user):
        """
        Returns True if the specified user can manage the Tournament.

        This method only checks superuser status and self.managers. It is up to
        the caller to check
        permissions, etc.
        """
        return user.is_superuser or self.managers.filter(pk=user.pk).exists()

    def can_be_viewed_by(self, user):
        """
        Returns False if the specified user is not allowed to view the Tournament.

        Published tournaments are visible to everyone.
        Unpublished tournaments are only visible to superusers and managers.
        """
        return self.is_published or self.can_be_managed_by(user)

    def can_be_deleted_by(self, user):
        """
        Returns False if the specified user is not allowed to delete the Tournament

        This method only checks self.managers and self.editable. It is up to
        the caller to check permissions, etc.
        """
        return self.can_be_changed_by(user)

    def powers_assigned_from_prefs(self):
        """
        Returns True if powers are assigned from preferences in any Round.

        That is, if power_assignment is PREFERENCES or any Pool overrides it to be.
        Intended for use in template code.
        """
        if self.power_assignment == PowerAssignMethods.PREFERENCES:
            return True
        if self.pk is None:
            return False
        return Pool.objects.filter(the_round__tournament=self,
                                   power_assignment=PowerAssignMethods.PREFERENCES).exists()

    @property
    def is_virtual(self):
        """
        Returns True if the Tournament is online,

        False if it is truly face-to-face.
        """
        return self.format == Formats.VFTF

    @property
    def show_game_urls(self):
        """
        Return a boolean indicating whether Game external_url should be displayed.
        """
        if self.delay_game_url_publication:
            # Wait until 24 hours after the end of the last Round
            # (we ignore timezone issues - the delay doesn't have to be precise)
            return (dt.date.today() > self.end_date + dt.timedelta(hours=24))
        return True

    def any_players_paid(self):
        """
        Return a boolean indicating whether any registered players are flagged as having paid.

        A return value of False may indicate that the TD is not using the paid flag.
        """
        return self.tournamentplayer_set.filter(paid=True).exists()

    def tournament_scoring_system_obj(self):
        """
        Return the TournamentScoringSystem object for the Tournament.

        Can raise InvalidScoringSystem.
        """
        # Find the scoring system to combine round scores into a tournament score
        return find_tournament_scoring_system(self.tournament_scoring_system)

    def round_scoring_system_obj(self):
        """
        Return the RoundScoringSystem object for the Tournament.

        Can raise InvalidScoringSystem.
        """
        # Find the scoring system to combine game scores into a round score
        return find_round_scoring_system(self.round_scoring_system)

    def non_power_awards(self):
        """
        Returns a QuerySet of all awards other than "Best Country" awards.
        """
        return Award.objects.filter(tournamentaward__tournament=self,
                                    power=None)

    def award_winners(self):
        """
        Returns a QuerySet of TournamentPlayers who received at least one award.
        """
        return self.tournamentplayer_set.filter(awardrecipient__isnull=False).distinct()

    def _calculated_scores(self, for_players=None):
        """
        Calculates the tournament scores for players who have attended

        for_players is an optional QuerySet of RoundPlayers to consider.
        Returns a dict, keyed by player, of float tournament scores.
        """
        system = self.tournament_scoring_system_obj()
        if for_players is None:
            t_scores = system.scores(RoundPlayer.objects.filter(the_round__tournament=self).distinct())
        else:
            t_scores = system.scores(for_players)
        return t_scores

    def scores_detail(self):
        """
        Returns the scores for everyone registered for the tournament.

        These scores are retrieved from the TournamentPlayers and represent
        the final scores if the tournament is over or the "if all games
            ended now" scores if it is ongoing.
        Returns a dict, keyed by player, of float tournament scores.
        """
        t_scores = {}
        for tp in self.tournamentplayer_set.select_related('player').order_by():
            t_scores[tp.player] = tp.score
        return t_scores

    def _top_pool(self):
        """Returns the Pool with determines_top_rankings set, or None"""
        # There can be only one Pool per Tournament with determines_top_rankings set
        return Pool.objects.filter(the_round__tournament=self,
                                   determines_top_rankings__isnull=False).first()

    def ranks_and_scores(self, after_round_num=None):
        """
        Returns the effective ranks and scores of everyone registered.

        Up-to-date ranks are retrieved from the database.
        Ranks for an intermediate round are calculated on demand.
        """
        top_pool = self._top_pool()

        # Snapshot path: use database annotations for ranking when no top-board override is active.
        if (after_round_num is not None) and (after_round_num < self.round_set.count()) and (top_pool is None):
            round_ids = list(self.round_set.order_by('start').values_list('id', flat=True)[:after_round_num])
            latest_snapshot_score = RoundPlayer.objects.filter(
                the_round__in=round_ids,
                player=models.OuterRef('player')
            ).order_by('-the_round__start', '-the_round').values('tournament_score')[:1]

            result = {}
            unranked_tps = self.tournamentplayer_set.filter(unranked=True).select_related('player').annotate(
                snapshot_score=Coalesce(models.Subquery(latest_snapshot_score), models.Value(0.0),
                                        output_field=models.FloatField())
            )
            for tp in unranked_tps:
                result[tp.player] = (Tournament.UNRANKED, tp.snapshot_score)

            ranked_tps = self.tournamentplayer_set.filter(unranked=False).select_related('player').annotate(
                snapshot_score=Coalesce(models.Subquery(latest_snapshot_score), models.Value(0.0),
                                        output_field=models.FloatField())
            ).annotate(
                place=models.Window(expression=Rank(), order_by=F('snapshot_score').desc())
            )
            for tp in ranked_tps:
                result[tp.player] = (tp.place, tp.snapshot_score)
            return result

        # For up-to-date results, just read directly from the database
        if (after_round_num is None) or (after_round_num >= self.round_set.count()):
            result = {}
            for tp in self.tournamentplayer_set.select_related('player').order_by():
                rank = tp.rank_override if tp.rank_override is not None else tp.calculated_rank
                result[tp.player] = (Tournament.UNRANKED if tp.unranked else rank, tp.score)
            return result

        # Otherwise, calculate everything, allowing for top board
        tp_rows = list(self.tournamentplayer_set.select_related('player').order_by())
        player_map = {tp.player_id: tp.player for tp in tp_rows}

        # Populate t_scores with a dict keyed by player id of scores.
        t_scores = {}
        for n, r in reversed(list(enumerate(self.round_set.order_by('start'),
                                            start=1))[:after_round_num]):
            for player_id, tournament_score in r.roundplayer_set.values_list('player_id',
                                                                               'tournament_score').order_by():
                if player_id not in t_scores:
                    t_scores[player_id] = tournament_score
        # Anyone who hadn't yet played scores zero.
        for player_id in player_map:
            if player_id not in t_scores:
                t_scores[player_id] = 0.0
        return self._calculate_ranks(t_scores)

    def _calculate_ranks(self, t_scores):
        """Add current tournament ranks to a dict of scores keyed by player id."""
        t_scores = t_scores.copy()
        top_pool = self._top_pool()
        tp_rows = list(self.tournamentplayer_set.select_related('player').order_by())
        player_map = {tp.player_id: tp.player for tp in tp_rows}
        unranked_player_ids = {tp.player_id for tp in tp_rows if tp.unranked}
        result = {}
        # First, deal with any unranked players
        for player_id in unranked_player_ids:
            # Take it out of scores and add it to result
            result[player_map[player_id]] = (Tournament.UNRANKED, t_scores.pop(player_id))
        # Figure out everyone's ranking
        # Start with first place
        rank = 1
        if top_pool is not None:
            # Some number of top board players get the top ranks
            # Starting with the player with the highest top board score
            top_gps = GamePlayer.objects.filter(game__pool=top_pool).select_related('player').order_by('-score',
                                                                                                         'tie_break_rank')
            last_score = None
            i = 0
            for gp in top_gps:
                if gp.player_id in unranked_player_ids:
                    continue
                i += 1
                # Equal tie_break_ranks will mess things up, but that's user error
                if (gp.score != last_score) or (gp.tie_break_rank is not None):
                    rank, last_score = i, gp.score
                    if rank > top_pool.determines_top_rankings:
                        # Everyone else, including this player, is just ranked by Tournament score
                        break
                # This player gets one of the top ranks
                player = gp.player
                result[player] = (rank, t_scores.pop(gp.player_id))

        ranked = add_ranks(t_scores, rank)
        ranked_players = {player_map[player_id]: rank_and_score
                          for player_id, rank_and_score in ranked.items()}
        return result | ranked_players

    def team_scores(self, after_round_num=None):
        """
        Returns the ranks and scores of all teams.

        If no round number is specified, it returns the "if all games ended now" results.
        If the specified round is still in progress, it returns the "if all games in the round
        ended now" results.
        Return a dict, keyed by Team, of 2-tuples containing integer rankings
        (1 for first place, etc) and float team scores.
        """
        if (after_round_num is None) or (after_round_num >= self.round_set.count()):
            return {team: (team.rank, team.score) for team in self.team_set.all()}

        t_scores = {}
        # Calculate the team scores after the specified round
        if self.num_games_in_team_score is None:
            # Every team member's score counts
            for team in self.team_set.all():
                t_scores[team] = 0.0
                for r in self.team_rounds().order_by('start'):
                    if r.number() > after_round_num:
                        break
                    t_scores[team] += team.gameplayers().filter(game__the_round=r).aggregate(Sum('score'))['score__sum']
        else:
            # Find all the relevant game scores for each team
            g_scores = {}
            for team in self.team_set.all():
                for r in self.team_rounds().order_by('start'):
                    if r.number() > after_round_num:
                        break
                    for gp in team.gameplayers().filter(game__the_round=r):
                        g_scores.setdefault(team, []).append(gp.score)
            # Now we can calculate the score for each team
            for team in self.team_set.all():
                t_scores[team] = sum(s for s in sorted(g_scores[team],
                                                       reverse=True)[:self.num_games_in_team_score])
        return add_ranks(t_scores)

    def _store_score(self, tp, scores, add_handicap):
        """
        Update tp.calculated_score in the database

        Also updates score if it was previously equal to calculated_score.

        tp is a TournamentPlayer
        scores is a dict, keyed by Player, of tournament scores for players who have played
        add_handicap is a bool that controls whether tp.handicap is added or not

        Sets score to 0 if the player is not in scores
        Otherwise if add_handicap is True, adds tp.handicap
        Saves the resulting score to the database
        """
        if tp.player not in scores:
            scores[tp.player] = 0.0
        elif add_handicap:
            scores[tp.player] += tp.handicap
        _save_score(tp, scores[tp.player])

    def update_scores(self, for_players=None):
        """
        Recalculate the scores for the Tournament and store them in the TournamentPlayers.

        Always sets calculated_score and calculated_rank. Also updates score if it was
        previously equal to calculated_score.

        If the Tournament has now ended, add Best Country awards to
        the appropriate TournamentPlayers.
        for_players is an optional QuerySet or list of Players that have changed.
        """
        rps = RoundPlayer.objects.filter(the_round__tournament=self).distinct()
        if for_players is not None:
            rps = rps.filter(player__in=for_players)
        scores = self._calculated_scores(rps)
        add_handicap = self.is_finished and self.handicaps
        # Save scores, including for anyone who has yet to attend a round
        if for_players is not None:
            for p in for_players:
                tp = self.tournamentplayer_set.get(player=p)
                self._store_score(tp, scores, add_handicap)
        else:
            for tp in self.tournamentplayer_set.order_by():
                self._store_score(tp, scores, add_handicap)
        ranks = self._calculate_ranks({tp.player_id: tp.score
                           for tp in self.tournamentplayer_set.order_by()})
        for tp in self.tournamentplayer_set.order_by():
            _save_rank(tp, ranks[tp.player][0])
        if self.is_finished:
            # Hand out Best Country awards
            for power, gp_list in self.best_countries().items():
                for tournament_award in self.tournamentaward_set.filter(award__power=power).select_related('award'):
                    for gp in gp_list:
                        # TODO What if this gets called more than once?
                        #      The simplistic approach is to nuke any pre-existing
                        #      Best Country awards, but that assumes that those
                        #      awards were assigned here. They may instead have
                        #      been done by hand by the TD, in which case we need
                        #      to keep them (and presumably not also give the award
                        #      to another player)
                        AwardRecipient.objects.get_or_create(tournament_award=tournament_award,
                                                             tournament_player=gp.tournamentplayer())

    def update_team_scores(self, for_players=None):
        """
        Recalculate the scores for Teams and store them in the Teams.
        Always updates calculated_score. Also updates score if it was previously
        equal to calculated_score.

        for_players is an optional QuerySet or list of Players that have changed.
        """
        # All teams containing any of the specified players should be updated
        teams = self.team_set.all()
        if for_players:
            teams = teams.filter(players__in=for_players)
        for team in teams:
            if self.num_games_in_team_score is None:
                gps = team.gameplayers()
                team_score = gps.aggregate(Sum('score', default=0))['score__sum']
            else:
                gps = team.gameplayers().order_by('-score')
                team_score = sum(gp.score for gp in gps[:self.num_games_in_team_score])
            _save_score(team, team_score)
        ranks = add_ranks({team: team.score for team in self.team_set.all()})
        for team in self.team_set.order_by():
            _save_rank(team, ranks[team][0])

    def winner(self):
        """
        Return the player who won, or None if the tournament isn't yet finished
        """
        if self.is_finished:
            winner = self.tournamentplayer_set.filter(unranked=False).annotate(
                effective_rank=Coalesce('rank_override', 'calculated_rank')
            ).filter(effective_rank=1).select_related('player').first()
            if winner is not None:
                return winner.player
        return None

    def round_numbered(self, number):
        """
        Return the Round (if any) of the tournament with the specified number.

        Can raise Round.DoesNotExist.
        """
        try:
            return self.round_set.all()[number - 1]
        except (IndexError, ValueError):
            pass
        # This allows this function to be used like QuerySet.get()
        raise Round.DoesNotExist

    def team_rounds(self):
        """
        Return a QuerySet with the Team Rounds (if any).
        """
        return self.round_set.filter(is_team_round=True)

    def team_rounds_finished(self):
        """
        Returns True if all Team Rounds have finished.
        """
        return not self.team_rounds().exclude(is_finished=True).exists()

    def _sort_best_country_list(self, gp_list):
        """
        Order a list of results with one power by rank

        Take the list of (GamePlayer, score, dots, unranked) 4-tuples
        for one country, and sort it into best country ordering
        (highest to lowest).
        """
        # First sort criterion is always whether they're ranked or not
        # Second and third are score and centre count, with the order they're
        # used depending on how the Tournament is set up.
        # For ranking, we want regular order (so False is before True),
        # for the others, we want reverse order (highest first)
        if self.best_country_criterion == BestCountryCriteria.SCORE:
            gp_list.sort(key=itemgetter(1, 2), reverse=True)
        else:
            gp_list.sort(key=itemgetter(2, 1), reverse=True)
        gp_list.sort(key=itemgetter(3))

    def best_countries(self, whole_list=False, after_round_num=None):
        """
        Find the best result for every power

        Returns a dict, indexed by GreatPower.
        If whole_list is False, each dict is a list of the GamePlayers doing
        best with each GreatPower.
        If whole_list is True, each dict is a list of lists of the GreatPowers
        in order. Usually each list will contain a single GreatPower, but tied
        GamePlayers will be in the same list. For example, three GamePlayers
        A, B, and C with scores of 2.0, 5.0, and 2.0 respectively would be
        returned as [[B], [A, C]].
        If after_round_num is None, determines the best countries if all games
        ended now. Otherwise, returns best countries after the specified round
        had completed.
        Note that this does not consider who was given any "best country" awards.
        """
        tuples = {power: [] for power in GreatPower.objects.all()}
        # If no Games exist, return a dict of empty lists
        if not Game.objects.filter(the_round__tournament=self).exists():
            return tuples
        # Populate tuples. Dict, keyed by GreatPower,
        # of lists of (GamePlayer, score, dots, unranked) 4-tuples
        unranked_by_player_id = dict(self.tournamentplayer_set.values_list('player_id',
                                                                           'unranked'))
        for gp in GamePlayer.objects.filter(game__the_round__tournament=self).select_related('power',
                                                       'player',
                                                       'game__the_round__tournament'):
            if not gp.power:
                continue
            if (after_round_num is not None) and (gp.game.the_round.number() > after_round_num):
                continue
            tuple_ = (gp, gp.score, gp.final_sc_count(), unranked_by_player_id.get(gp.player_id, False))
            tuples[gp.power].append(tuple_)
        for power in tuples:
            self._sort_best_country_list(tuples[power])
        retval = {}
        if whole_list:
            for power in tuples:
                retval[power] = []
                # Store the score, dot count, and unranked for the last tuple accessed
                last = (None, None, None)
                while len(tuples[power]):
                    tup = tuples[power].pop(0)
                    nxt = tup[1:]
                    if nxt == last:
                        # Tie - append to current list
                        retval[power][-1].append(tup[0])
                    else:
                        # No tie - start a new list
                        retval[power].append([tup[0]])
                    last = nxt
            return retval
        # Filter out all except the best for each country
        for power in tuples:
            if not tuples[power]:
                retval[power] = []
                continue
            best_gp, best_score, best_dots, best_unranked = tuples[power].pop(0)
            list_ = [best_gp]
            for gp, score, dots, unranked in tuples[power]:
                # It's only a tie if all three criteria match
                if (score == best_score) and (dots == best_dots) and (unranked == best_unranked):
                    list_.append(gp)
            retval[power] = list_
        return retval

    def background(self, mask=MASK_ALL_BG):
        """
        Returns a list of background strings for the tournament
        """
        results = []
        is_league = self.is_league()
        event_kind = EventKinds.LEAGUE if is_league else EventKinds.TOURNAMENT
        for tp in self.tournamentplayer_set.select_related('player').order_by():
            results += tp.player.background(mask=mask,
                                            event_kind=event_kind)
        if (mask & MASK_SERIES_WINS) != 0:
            # Add in background for any series this Tournament is in
            for s in self.series_set.all():
                defending_tournament = s.tournaments.filter(start_date__lt=self.start_date).order_by('-start_date').first()
                if defending_tournament and defending_tournament.scores_are_public:
                    p = defending_tournament.winner()
                    if p and self.tournamentplayer_set.filter(player=p).exists():
                        results.append(_('%(name)s is the defending %(series)s champion, having won %(tourney)s')
                                       % {'name': p, 'series': s,
                                          'tourney': defending_tournament})
                for t in s.tournaments.all():
                    if not t.scores_are_public:
                        continue
                    p = t.winner()
                    if not p:
                        continue
                    # Is the winner of that Tournament also playing in this one?
                    if self.tournamentplayer_set.filter(player=p).exists():
                        results.append(_('%(name)s won %(tourney)s')
                                       % {'name': p, 'tourney': t})
        # Shuffle the resulting list
        random.shuffle(results)
        return results

    def game_set(self):
        """
        Returns a queryset of all the Games in the Tournament
        """
        return Game.objects.filter(the_round__tournament=self)

    def current_round(self):
        """
        Returns the Round in progress, or None
        """
        # Rely on the default ordering
        rds = self.round_set.reverse().prefetch_related('game_set')
        for r in rds:
            if r.in_progress():
                return r
        # If no round is in progress, return the first unfinished round
        rds = rds.reverse()
        for r in rds:
            if not r.is_finished:
                return r
        return None

    def set_is_finished(self):
        """
        Sets is_finished to True if the tournament has rounds, and they are all finished.
        """
        rds = self.round_set.order_by()
        # If there are no rounds, the tournament can't have started
        if not rds:
            return
        # Look for any unfinished round
        self.is_finished = not rds.filter(is_finished=False).exists()
        self.save(update_fields=['is_finished'])

    def in_progress(self):
        """
        Determines whether the Tournament has started but not yet finished.

        Returns True if the tournament has rounds, any is in progress,
        and not all have finished.
        Returns False otherwise.
        """
        r = self.current_round()
        if r is None:
            # Either no rounds, or all are finished
            return False
        if r.number() != 1:
            # First round is finished
            return True
        # r is round 1, so the tournament is in_progress if the round is
        return r.in_progress()

    def wdd_url(self):
        """URL for this tournament in the World Diplomacy Database, if known."""
        if self.wdd_tournament_id:
            return WDD_BASE_RESULTS_URL + f'tournament_class.php?id_tournament={self.wdd_tournament_id}'
        return u''

    def wdr_url(self):
        """URL for this tournament in the World Diplomacy Reference, if known."""
        if self.wdr_tournament_id:
            return WDR_BASE_URL + f'tournaments/{self.wdr_tournament_id}'
        return u''


class DBNCoverage(models.Model):
    """
    A Diplomacy Broadcast Network broadcast for a Tournament.
    """
    MAX_DESC_LENGTH = 80

    tournament = models.ForeignKey(Tournament,
                                   on_delete=models.CASCADE,
                                   verbose_name=gettext_lazy('tournament'))
    dbn_url = models.URLField(verbose_name=gettext_lazy('DBN URL on YouTube'))
    description = models.CharField(max_length=MAX_DESC_LENGTH,
                                   verbose_name=gettext_lazy('description'))

    class Meta:
        verbose_name = gettext_lazy('DBN coverage')
        verbose_name_plural = gettext_lazy('DBN coverages')

    def __str__(self):
        return f'{self.tournament} {self.description}'


class NameSlugField(models.SlugField):
    """Auto-generate a slug from the model's name field """
    description = "A SlugField that is auto-populated from the model's name field"

    def pre_save(self, model_instance, add):
        slug = super().pre_save(model_instance, add)
        if not slug:
            slug = slugify(model_instance.name)
            setattr(model_instance, self.attname, slug)
        return slug


# Deprecated original name, for migrations
SeriesSlugField = NameSlugField


class Series(models.Model):
    """
    A series of Diplomacy tournaments, related in some way.

    For example each year's occurrance of an annual Tournament.
    """
    MAX_NAME_LENGTH = 60

    name = models.CharField(max_length=MAX_NAME_LENGTH,
                            unique=True,
                            verbose_name=gettext_lazy('name'))
    description = models.TextField(blank=True, verbose_name=gettext_lazy('description'))
    tournaments = models.ManyToManyField(Tournament,
                                         verbose_name=gettext_lazy('tournaments'))
    slug = NameSlugField(unique=True, verbose_name=gettext_lazy('slug'))

    class Meta:
        ordering = ['name']
        verbose_name_plural = gettext_lazy('Series')
        verbose_name = gettext_lazy('series')

    def __str__(self):
        return f'{self.name}'

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('series_detail', args=[self.slug])


class TPPlayerField(models.CharField):
    """Default to match the Player if not provided """
    description = "During model creation, copies the same field from model.player if it wasn't given a value"

    def pre_save(self, model_instance, add):
        val = super().pre_save(model_instance, add)
        # For new objects with no value set...
        if add and not val:
            # ... use the field of the same name from the Player
            val = getattr(model_instance.player, self.attname)
            setattr(model_instance, self.attname, val)
        return val


class TPUnrankedField(models.BooleanField):
    """Default from the Player and Tournament """
    description = "Defaults to True if the player is a manager of the tournament"

    def pre_save(self, model_instance, add):
        val = super().pre_save(model_instance, add)
        # For new objects with no value set...
        if add and not val:
            user = model_instance.player.user
            val = (user is not None) and user.tournament_set.filter(pk=model_instance.tournament.pk).exists()
            setattr(model_instance, self.attname, val)
        return val


class Team(models.Model):
    """
    A team of Players within a Tournament
    """
    MAX_NAME_LENGTH = 20

    tournament = models.ForeignKey(Tournament,
                                   on_delete=models.CASCADE,
                                   verbose_name=gettext_lazy('tournament'))
    name = models.CharField(max_length=MAX_NAME_LENGTH,
                            help_text=gettext_lazy(u'Must be unique within the tournament'),
                            verbose_name=gettext_lazy('name'))
    score = models.FloatField(default=0.0,
                              help_text=gettext_lazy('Score for the team'),
                              verbose_name=gettext_lazy('score'))
    calculated_score = models.FloatField(default=0.0,
                                         help_text=gettext_lazy('Score as calculated by the system'),
                                         verbose_name=gettext_lazy('calculated score'))
    calculated_rank = models.PositiveSmallIntegerField(default=0,
                                                        help_text=gettext_lazy('Rank as calculated by the system'),
                                                       verbose_name=gettext_lazy('calculated rank'))
    rank_override = models.PositiveSmallIntegerField(null=True,
                                                      blank=True,
                                                      validators=[MaxValueValidator(Tournament.UNRANKED - 1)],
                                                      help_text=gettext_lazy('Official rank override'),
                                                     verbose_name=gettext_lazy('rank override'))
    players = models.ManyToManyField(Player, verbose_name=gettext_lazy('players'))

    class Meta:
        ordering = ['name']
        constraints = [
            # Team name must be unique within the Tournament
            models.UniqueConstraint(fields=['tournament', 'name'],
                                    name='unique_tournament_name'),
        ]
        verbose_name = gettext_lazy('team')
        verbose_name_plural = gettext_lazy('teams')

    def __str__(self):
        return _("%(team)s at %(tourney)s") % {'team': self.name,
                                               'tourney': self.tournament}

    @property
    def rank(self):
        """Return the official rank, or the calculated rank if not overridden."""
        return self.rank_override if self.rank_override is not None else self.calculated_rank

    def clean(self):
        """
        Validate the object.

        Tournament uses teams.
        Team doesn't have too many players.
        All players are registered in the tournament.
        No player is in more than one team.
        No unranked player is in the team.
        """
        if not self.tournament.team_size:
            raise ValidationError(_("Tournament doesn't use teams"))

        # Many-to-many players only exist on saved Team instances.
        if self.pk is None:
            return

        players = list(self.players.all())
        errors = []

        if len(players) > self.tournament.team_size:
            errors.append(_('Team has too many players'))

        for player in players:
            try:
                tp = TournamentPlayer.objects.get(tournament=self.tournament,
                                                  player=player)
            except TournamentPlayer.DoesNotExist:
                errors.append(ValidationError(_('%(player)s is not registered for this tournament'),
                                              code='player_not_registered',
                                              params={'player': player,
                                                      'player_id': player.pk}))
                continue

            if tp.unranked:
                errors.append(ValidationError(_('%(player)s is unranked and cannot be in a team'),
                                              code='player_unranked',
                                              params={'player': player,
                                                      'player_id': player.pk}))

            if Team.objects.filter(tournament=self.tournament,
                                   players=player).exclude(pk=self.pk).exists():
                errors.append(ValidationError(_('%(player)s appears in multiple teams'),
                                              code='player_in_multiple_teams',
                                              params={'player': player,
                                                      'player_id': player.pk}))

        if errors:
            raise ValidationError({'players': errors})

    def gameplayers(self):
        """
        Returns a QuerySet of the Team's GamePlayers for the team round(s).
        """
        return GamePlayer.objects.filter(game__the_round__tournament=self.tournament,
                                         game__the_round__is_team_round=True,
                                         player__in=self.players.all())

    def results(self):
        """
        Returns a list of Game results for the Team

        Returns a list with self.tournament.team_size entries.
        Each entry is a dict with keys player (the Player) and gameplayers (list of Gamplayers).
        """
        retval = []
        for p in self.players.all():
            entry = {'player': p}
            gps = p.gameplayer_set.filter(game__the_round__tournament=self.tournament,
                                          game__the_round__is_team_round=True)
            entry['gameplayers'] = list(gps)
            retval.append(entry)
        # Add empty entries if the team isn't full
        for i in range(self.tournament.team_size - self.players.count()):
            retval.append({'player': None, 'gameplayers': []})
        return retval

    def score_is_final(self):
        """
        Can the score for this team still change?

        Returns True if the score attribute represents the final score for the Team,
        False if it is the "if all games ended now" score.
        """
        # If any of this team's players Game scores aren't final, the team score isn't final
        for gp in self.gameplayers():
            if not gp.score_is_final():
                return False
        # If any team round has not yet started, scores could change
        for r in self.tournament.team_rounds().filter(is_finished=False):
            if not r.in_progress():
                return False
        return True


class TournamentPlayer(models.Model):
    """
    One player in a tournament
    """
    MAX_BACKSTABBR_USERNAME_LENGTH = 40

    player = models.ForeignKey(Player,
                               on_delete=models.CASCADE,
                               verbose_name=gettext_lazy('player'))
    tournament = models.ForeignKey(Tournament,
                                   on_delete=models.CASCADE,
                                   verbose_name=gettext_lazy('tournament'))
    score = models.FloatField(default=0.0,
                              help_text=gettext_lazy("Player's score for the tournament as a whole"),
                              verbose_name=gettext_lazy('score'))
    calculated_score = models.FloatField(default=0.0,
                                         help_text=gettext_lazy('Score as calculated by the system'),
                                         verbose_name=gettext_lazy('calculated score'))
    calculated_rank = models.PositiveSmallIntegerField(default=0,
                                                       help_text=gettext_lazy('Rank as calculated by the system'),
                                                       verbose_name=gettext_lazy('calculated rank'))
    rank_override = models.PositiveSmallIntegerField(null=True,
                                                     blank=True,
                                                     validators=[MaxValueValidator(Tournament.UNRANKED - 1)],
                                                     help_text=gettext_lazy('Official rank override'),
                                                     verbose_name=gettext_lazy('rank override'))
    handicap = models.FloatField(default=0.0,
                                 help_text=gettext_lazy('Secret bonus score added after all games end. Only used if enabled for the Tournament'),
                                 verbose_name=gettext_lazy('handicap'))
    unranked = TPUnrankedField(default=False,
                               verbose_name=gettext_lazy('Ineligible for awards'),
                               help_text=gettext_lazy('Set this to ignore this player when determining rankings'))
    uuid_str = models.CharField(max_length=36,
                                blank=True,
                                verbose_name=gettext_lazy('uuid str'))
    backstabbr_username = TPPlayerField(max_length=MAX_BACKSTABBR_USERNAME_LENGTH,
                                        blank=True,
                                        help_text=gettext_lazy('Username on the backstabbr website'),
                                        verbose_name=gettext_lazy('backstabbr username'))
    location = TPPlayerField(max_length=60,
                             blank=True,
                             verbose_name=gettext_lazy('location'))
    paid = models.BooleanField(default=False,
                               help_text=gettext_lazy('Have they paid any registration fee?'),
                               verbose_name=gettext_lazy('paid'))

    class Meta:
        ordering = ['player']
        # Each player can only be in each tournament once
        constraints = [
            models.UniqueConstraint(fields=['player', 'tournament'],
                                    name='unique_player_tournament'),
        ]
        verbose_name = gettext_lazy('tournament player')
        verbose_name_plural = gettext_lazy('tournament players')

    def __str__(self):
        return _('%(player)s at %(tourney)s') % {'tourney': self.tournament,
                                                 'player': self.player}

    @property
    def awards(self):
        """QuerySet of Awards received by this TournamentPlayer."""
        return Award.objects.filter(tournamentaward__awardrecipient__tournament_player=self)

    def save(self, *args, **kwargs):
        """Store the TournamentPlayer in the database"""
        is_new = self.pk is None
        update_fields = kwargs.get('update_fields')
        check_unranked_changed = (not is_new) and ((update_fields is None) or ('unranked' in update_fields))
        if check_unranked_changed:
            old_unranked = type(self).objects.get(pk=self.pk).unranked
        super().save(*args, **kwargs)
        # Update Player if things have changed
        if ((self.location != self.player.location) or
            (self.backstabbr_username != self.player.backstabbr_username)):
            self.player.location = self.location
            self.player.backstabbr_username = self.backstabbr_username
            self.player.save(update_fields=['location', 'backstabbr_username'])
        # Update background info when a player is added to the Tournament (only)
        if is_new:
            # Views can check this to report failure to the user
            self.prefs_email_result = send_prefs_email(self)
            add_player_bg(self.player)
        if is_new or (check_unranked_changed and (old_unranked != self.unranked)):
            self.tournament.update_scores([self.player])

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('tournament_player_detail', args=[str(self.tournament_id),
                                                         str(self.id)])

    def team(self):
        """
        Returns the Team the Player was on in the Tournament, if any, or None.
        """
        try:
            return self.player.team_set.get(tournament=self.tournament)
        except Team.DoesNotExist:
            return None

    def score_is_final(self):
        """
        Returns True if the score attribute cannot now change

        Returns True if the score attribute represents the final score for the TournamentPlayer,
        False if it is the "if all games ended now" score.
        """
        t = self.tournament
        if t.is_finished:
            return True
        if t.handicaps:
            # Handicaps are added after all games end
            return False
        system = t.tournament_scoring_system_obj()
        if system.uses_round_scores:
            # If any round score for this player isn't final, this score also could change
            for rp in self.roundplayers():
                if not rp.score_is_final():
                    return False
        final_round = t.round_set.last()
        if (final_round is None) or not final_round.in_progress():
            # There are more rounds to go, so more opportunities to score
            return False
        if not system.uses_round_scores:
            # If the final Round is in progress, just check all their Games
            for gp in self.gameplayers():
                if not gp.score_is_final():
                    return False
            return True
        # The final Round has started
        # They're either not playing in it
        # or they are playing and we already checked their round score,
        # and it can't change
        return True

    def score_to_show(self):
        """
        Tournament score to show for the player.

        Returns either the current "if all games ended now" score or the
        score after the last finished Round, depending on the Tournament
        attributes.
        """
        t = self.tournament
        if t.is_finished or t.show_current_scores:
            return self.score
        rp = self.roundplayers().filter(the_round__is_finished=True).last()
        if rp:
            return rp.tournament_score
        # No Round they played in has finished yet
        return 0.0

    @property
    def rank(self):
        """
        Return the player's effective overall tournament rank.

        Returns Tournament.UNRANKED if self.unranked is True.
        """
        if self.unranked:
            return Tournament.UNRANKED
        if self.rank_override is not None:
            return self.rank_override
        return self.calculated_rank

    def roundplayers(self):
        """
        Returns a QuerySet for the corresponding RoundPlayers.
        """
        return self.player.roundplayer_set.filter(the_round__tournament=self.tournament).distinct()

    def gameplayers(self):
        """
        Returns a QuerySet for the corresponding GamePlayers.
        """
        return self.player.gameplayer_set.filter(game__the_round__tournament=self.tournament).distinct()

    def rounds_played(self):
        """
        Returns the number of Rounds in which the Player actually played.
        """
        # I suspect there's some clever QuerySet stuff that could avoid the loop...
        return sum(1 for rp in self.roundplayers() if rp.gameplayers().exists())

    def create_preferences_from_string(self, the_string):
        """
        Create Preferences for the player as specified in the_string

        Given a string like "AEGFIRT", creates the corresponding Preferences
        in the database.
        Powers will be assigned a ranking from 1 for the first.
        Excluded powers will be unranked.
        Any pre-existing preferences for the player will be deleted.
        Raises InvalidPreferenceList if anything is wrong with the string.
        """
        # Convert the preference string to all uppercase
        # TODO This assumes English power abbreviations
        the_string = the_string.upper()
        try:
            validate_preference_string(the_string)
        except ValidationError as e:
            raise InvalidPreferenceList from e
        # Remove any existing preferences for this player
        self.preference_set.all().delete()
        to_power = {}
        for p in GreatPower.objects.all():
            to_power[p.abbreviation] = p
        # Go through the string, creating Preferences
        with transaction.atomic():
            for i, c in enumerate(the_string, 1):
                Preference.objects.create(player=self, power=to_power[c], ranking=i)

    def prefs_string(self):
        """
        Returns the Preferences for this TournamentPlayer as a string.

        More-or-less the inverse of create_preferences_from_string().
        """
        # TODO This returns the preference string in English
        ret = []
        for p in self.preference_set.all():
            ret.append(p.power.abbreviation)
        return ''.join(ret)

    def get_prefs_url(self):
        """
        Returns the absolute URL to update the preferences for this TournamentPlayer.
        """
        if not self.uuid_str:
            self._generate_uuid()
        if self.tournament.powers_assigned_from_prefs():
            path = reverse('player_prefs',
                           args=[str(self.tournament_id), self.uuid_str])
        else:
            raise InvalidPowerAssignmentMethod(self.tournament.power_assignment)
        return f'https://{settings.HOSTNAME}{path}'

    def _generate_uuid(self):
        """
        Populates the uuid_str attribute.
        """
        self.uuid_str = str(uuid.uuid4())
        self.save(update_fields=['uuid_str'])


class SeederBias(models.Model):
    """
    Tell the game seeder to avoid putting two players in the same game.
    """
    player1 = models.ForeignKey(TournamentPlayer,
                                on_delete=models.CASCADE,
                                verbose_name=gettext_lazy('player1'))
    player2 = models.ForeignKey(TournamentPlayer,
                                on_delete=models.CASCADE,
                                related_name='second_seederbias_set',
                                verbose_name=gettext_lazy('player2'))

    class Meta:
        verbose_name_plural = gettext_lazy('Seeder biases')
        # Only one weighting per pair of players
        constraints = [
            models.UniqueConstraint(fields=['player1', 'player2'],
                                    name='unique_player_pair'),
            models.CheckConstraint(check=~models.Q(player1=models.F("player2")),
                                   name='players_must_differ'),
        ]
        verbose_name = gettext_lazy('seeder bias')

    def __str__(self):
        return _("%(p1)s and %(p2)s at %(tourney)s") % {'p1': self.player1.player,
                                                        'p2': self.player2.player,
                                                        'tourney': self.player1.tournament}

    def clean(self):
        """
        Validate the object.

        All players are from the same Tournament.
        """
        if self.player1.tournament != self.player2.tournament:
            params = {'player1_tournament_id': self.player1.tournament_id,
                      'player2_tournament_id': self.player2.tournament_id}
            message = _('The players must be playing the same tournament')
            raise ValidationError({
                'player1': ValidationError(message,
                                           code='different_tournaments',
                                           params=params),
                'player2': ValidationError(message,
                                           code='different_tournaments',
                                           params=params),
            })


class Preference(models.Model):
    """
    How much a player wants to play a particular power.
    """
    player = models.ForeignKey(TournamentPlayer,
                               on_delete=models.CASCADE,
                               verbose_name=gettext_lazy('player'))
    power = models.ForeignKey(GreatPower,
                              on_delete=models.CASCADE,
                              verbose_name=gettext_lazy('power'))
    ranking = models.PositiveSmallIntegerField(validators=[MinValueValidator(1),
                                                           validate_max_greatpowers],
                                               verbose_name=gettext_lazy('ranking'))

    class Meta:
        constraints = [
            # Each player can only have one ranking per power
            models.UniqueConstraint(fields=['player', 'power'],
                                    name='unique_player_power'),
            # Every ranking by a player must be unique
            models.UniqueConstraint(fields=['player', 'ranking'],
                                    name='unique_player_ranking'),
        ]
        # Highest-rank first
        ordering = ['ranking']
        verbose_name = gettext_lazy('preference')
        verbose_name_plural = gettext_lazy('preferences')

    def __str__(self):
        return _('%(player)s ranks %(power)s at %(rank)d') % {'player': self.player,
                                                              'power': self.power.name,
                                                              'rank': self.ranking}


class Round(models.Model):
    """
    A single round of a Tournament
    """
    tournament = models.ForeignKey(Tournament,
                                   on_delete=models.CASCADE,
                                   verbose_name=gettext_lazy('tournament'))
    # How do we score games in this round ?
    # This is the name of a GameScoringSystem object
    # There have been tournaments using multiple scoring systems, one per round
    scoring_system = models.CharField(validators=[validate_game_scoring_system],
                                      max_length=GameScoringSystem.MAX_NAME_LENGTH,
                                      verbose_name=gettext_lazy(u'Game scoring system'),
                                      choices=get_scoring_systems(G_SCORING_SYSTEMS),
                                      help_text=gettext_lazy(u'How to calculate a score for one game'))
    dias = models.BooleanField(verbose_name=gettext_lazy(u'Draws Include All Survivors'))
    start = models.DateTimeField(verbose_name=gettext_lazy('start'))
    final_year = models.PositiveSmallIntegerField(blank=True,
                                                  null=True,
                                                  validators=[validate_year],
                                                  verbose_name=gettext_lazy('final year'))
    earliest_end_time = models.DateTimeField(blank=True,
                                             null=True,
                                             verbose_name=gettext_lazy('earliest end time'))
    latest_end_time = models.DateTimeField(blank=True,
                                           null=True,
                                           verbose_name=gettext_lazy('latest end time'))
    enable_check_in = models.BooleanField(default=False,
                                          verbose_name=gettext_lazy(u'Enable self-check-ins'))
    check_in_email_sent = models.BooleanField(default=False,
                                              verbose_name=gettext_lazy('check-in email sent'))
    board_call_sent = models.BooleanField(default=False,
                                          verbose_name=gettext_lazy('board call sent'))
    is_finished = models.BooleanField(default=False,
                                      verbose_name=gettext_lazy('is finished'))
    is_team_round = models.BooleanField(default=False,
                                        verbose_name=gettext_lazy('is team round'))
    seed_generation = models.PositiveIntegerField(
        default=0,
        verbose_name=gettext_lazy('seed generation'),
        help_text=gettext_lazy('Internal generation used to prevent concurrent board seeding.'))

    class Meta:
        ordering = ['start']
        constraints = [
            models.CheckConstraint(check=Q(final_year__gte=FIRST_YEAR) | Q(final_year__isnull=True),
                                   name='%(class)s_final_year_valid'),
            models.CheckConstraint(check=(Q(earliest_end_time__isnull=True) & Q(latest_end_time__isnull=True))
                                          | Q(latest_end_time__gte=F('earliest_end_time')),
                                   name='%(class)s_end_times_valid'),
            models.UniqueConstraint(fields=['tournament', 'start'],
                                    name='unique_tournament_start'),
        ]
        verbose_name = gettext_lazy('round')
        verbose_name_plural = gettext_lazy('rounds')

    def __str__(self):
        if self.pk is None:
            # The Round has no database row - e.g. it has just been deleted,
            # but Django is still building a log message for it. number() can't
            # find it in its Tournament, so fall back to a label without the
            # round number.
            return _(u'%(tournament)s round') % {'tournament': self.tournament}
        return _(u'%(tournament)s round %(round)d') % {'tournament': self.tournament,
                                                       'round': self.number()}

    def save(self, *args, **kwargs):
        """
        Save the object to the database.

        If scoring_system attribute may have changed, updates score attributes of any
        GamePlayers and corresponding RoundPlayers and TournamentPlayers.
        If is_finished may have changed, calls Tournament.set_is_finished().
        """
        super().save(*args, **kwargs)

        if ('update_fields' not in kwargs) or ('scoring_system' in kwargs['update_fields']):
            # Change may affect the scoring
            try:
                validate_game_scoring_system(self.scoring_system)
            except ValidationError:
                pass
            else:
                # Re-score all Games. This will call self.update_scores()
                for g in self.game_set.order_by():
                    g.update_scores()

        if ('update_fields' not in kwargs) or ('is_team_round' in kwargs['update_fields']):
            self.tournament.update_team_scores()

        # Some change may affect the is_finished attribute of the Tournament
        if ('update_fields' not in kwargs) or ('is_finished' in kwargs['update_fields']):
            self.tournament.set_is_finished()

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('round_detail',
                       args=[str(self.tournament_id), str(self.number())])

    def clean(self):
        """
        Validate the object.

        Can't be a team round in a tournament without teams.
        """
        if self.is_team_round and not self.tournament.team_size:
            raise ValidationError({'is_team_round': _('Team rounds can only happen in tournaments with teams')})

    def game_scoring_system_obj(self):
        """
        Return the GameScoringSystem for the Round.

        Can raise InvalidScoringSystem.
        """
        # Find the scoring system to score games in this Round
        return find_game_scoring_system(self.scoring_system)

    def scores(self):
        """
        Returns the scores for everyone who played in the round.

        Returns a dict, keyed by Player, of floats.
        """
        retval = {}
        for p in self.roundplayer_set.select_related('player').order_by('player'):
            retval[p.player] = p.score
        return retval

    def _score_non_players(self, non_players):
        """
        Returns a dict, indexed by player key, of scores.

        non_players is a QuerySet of RoundPlayers representing players who were
        present for a Round but voluteered to sit out.
        """
        retval = {}
        # Give the appropriate points to anyone who agreed to sit out
        for rp in non_players:
            if self.tournament.non_player_round_score_once:
                # If the "sitting out" bonus is only allowed once and they've sat out multiple rounds, they get zero
                bonus_already_given = False
                for r in rp.the_round.tournament.round_set.all():
                    if r == rp.the_round:
                        break
                    rps_exists = RoundPlayer.objects.filter(the_round=r,
                                                            player=rp.player).exists()
                    gps_exists = GamePlayer.objects.filter(game__the_round=r,
                                                           player=rp.player).exists()
                    if rps_exists and not gps_exists:
                        # Player also didn't play in this earlier round
                        bonus_already_given = True
                        break
                if bonus_already_given:
                    retval[rp.player] = 0.0
                    continue
            retval[rp.player] = self.tournament.non_player_round_score
        return retval

    def update_scores(self, for_players=None):
        """
        Updates every RoundPlayer's score attribute.

        If the Round is ongoing, this will be the "if all games ended now" score.
        If for_players is provided, it should be a list or QuerySet of Players
        whose scores should change.
        Just the scores of the RoundPlayers corresponding to those Players will be updated.
        Always updates calculated_score. Also updates score if if was previously equal to
        calculated_score.
        If for_players is not provided, every RoundPlayer's score will be updated.
        This method also calls to update the corresponding TournamentPlayers' scores.
        """
        system = self.tournament.round_scoring_system_obj()
        gps = GamePlayer.objects.filter(game__the_round=self).distinct()
        if for_players is not None:
            gps = gps.filter(player__in=for_players)
        rps = self.roundplayer_set.order_by()
        if for_players is not None:
            rps = rps.filter(player__in=for_players)
        rps = list(rps.select_related('player'))
        changed_score_rps = {}
        fields = ['calculated_score']
        if system:
            scores = system.scores(gps)
            missing = object()
            for rp in rps:
                score = scores.get(rp.player, missing)
                if score is not missing and rp.score != score:
                    if rp.calculated_score == rp.score:
                        rp.score = score
                        fields = ['score', 'calculated_score']
                    rp.calculated_score = score
                    changed_score_rps[rp.pk] = rp
        else:
            # Clear out any old scores, in case the scoring system changed
            for rp in rps:
                if rp.score != 0.0:
                    if rp.calculated_score == rp.score:
                        rp.score = 0.0
                        fields = ['score', 'calculated_score']
                    rp.calculated_score = 0.0
                    changed_score_rps[rp.pk] = rp
        # Identify any players who were checked in but didn't play
        gp_player_ids = set(gps.values_list('player_id', flat=True))
        non_players = [rp for rp in rps if rp.player_id not in gp_player_ids]
        # Figure out scores for non-players
        scores = self._score_non_players(non_players)
        for rp in non_players:
            score = scores[rp.player]
            if rp.score != score:
                if rp.calculated_score == rp.score:
                    rp.score = score
                    fields = ['score', 'calculated_score']
                rp.calculated_score = score
                changed_score_rps[rp.pk] = rp
        if changed_score_rps:
            RoundPlayer.objects.bulk_update(changed_score_rps.values(), fields)
        # That could change the Tournament scoring for those Players
        self.tournament.update_scores(for_players)
        if self.is_team_round:
            self.tournament.update_team_scores(for_players)
        # Cache the players' tournament scores
        # Most of the time, this is called for the current round,
        # but we need to be careful if a later round has started
        rps2 = RoundPlayer.objects.none()
        next_one = False
        for next_round in self.tournament.round_set.all():
            if next_round == self:
                next_one = True
            elif next_one:
                break
            rps2 |= next_round.roundplayer_set.order_by()
        # Is there a later round, and if so, has it got Games (and thus potentially scores) ?
        if (next_round != self) and (next_round.game_set.exists()):
            # Figure out tournament scores without any later rounds
            if for_players is not None:
                rps2 = rps2.filter(player__in=for_players)
            t_scores = self.tournament._calculated_scores(rps2)
            changed_tournament_score_rps = {}
            for rp in rps:
                tournament_score = t_scores.get(rp.player, 0.0)
                if rp.tournament_score != tournament_score:
                    rp.tournament_score = tournament_score
                    changed_tournament_score_rps[rp.pk] = rp
        else:
            # Tournament score calculated earlier doesn't include any later Rounds
            tp_scores = dict(self.tournament.tournamentplayer_set.filter(
                player_id__in=[rp.player_id for rp in rps]
            ).values_list('player_id', 'score'))
            changed_tournament_score_rps = {}
            for rp in rps:
                tournament_score = tp_scores.get(rp.player_id, 0.0)
                if rp.tournament_score != tournament_score:
                    rp.tournament_score = tournament_score
                    changed_tournament_score_rps[rp.pk] = rp
        if changed_tournament_score_rps:
            RoundPlayer.objects.bulk_update(changed_tournament_score_rps.values(), ['tournament_score'])

    def set_is_finished(self):
        """
        Sets self.is_finished to True if the Round has games, and they have all finished.
        Calls self.tournament.set_is_finished() if the round has finished.
        """
        gs = self.game_set.order_by()
        if not gs:
            # Rounds with no games can't have started
            return
        self.is_finished = not gs.filter(is_finished=False).exists()
        self.save(update_fields=['is_finished'])

    def in_progress(self):
        """
        Has the Round started but not yet finished?

        Returns True if the Round has RoundPlayers (i.e. roll call has happened)
        or Games, and it hasn't finished.
        """
        if self.is_finished:
            return False
        return self.roundplayer_set.exists() or self.game_set.exists()

    def show_scores(self):
        """
        Whether to show scores from this Round or not.
        """
        return self.is_finished or self.tournament.show_current_scores

    def number(self):
        """
        Which round within the tournament is this one ?
        """
        rounds = self.tournament.round_set.all()
        for count, r in enumerate(rounds, 1):
            if r == self:
                return count
        raise AssertionError("Round doesn't exist within its own tournament")

    def is_last(self):
        """
        Is this the last round of the tournament ?
        """
        return self == self.tournament.round_set.order_by('start').last()

    def board_call_msg(self):
        """
        The Games in this Round, formatted as a message

        Returns a message listing the boards, players, and powers for the Round,
        suitable for sending by email or posting to discord.
        """
        text = _('Round %(number)d Board Call\n\n') % {'number': self.number()}
        pool_set = self.pool_set.prefetch_related('game_set')
        # Group by Pool if the Round has Pools
        if pool_set:
            retval = text
            for pool in pool_set:
                retval += '\n'.join([g.board_call_msg() for g in pool.game_set.all()])
            return retval
        return text + '\n'.join([g.board_call_msg() for g in self.game_set.all()])

    def background(self, mask=MASK_ALL_BG):
        """
        Returns a list of background strings for the round
        """
        results = []
        number = self.number()
        if (mask & MASK_ROUND_ENDPOINTS) != 0 and self.earliest_end_time:
            results.append(_('Round %(round)d could end at %(time)s at the earliest.')
                           % {'round': number,
                              'time': formats.time_format(django_timezone.localtime(self.earliest_end_time))})
        if (mask & MASK_ROUND_ENDPOINTS) != 0 and self.latest_end_time:
            results.append(_('Round %(round)d could end at %(time)s at the latest.')
                           % {'round': number,
                              'time': formats.time_format(django_timezone.localtime(self.latest_end_time))})
        if (mask & MASK_ROUND_ENDPOINTS) != 0 and self.final_year:
            results.append(_(u'Round %(round)d will end after playing year %(year)d.')
                           % {'round': number,
                              'year': self.final_year})
        # Shuffle the resulting list
        random.shuffle(results)
        return results


class Pool(models.Model):
    """
    Rounds can optionally be divided into Pools
    """
    MAX_NAME_LENGTH = 20

    the_round = models.ForeignKey(Round,
                                  on_delete=models.CASCADE,
                                  verbose_name=gettext_lazy('the round'))
    name = models.CharField(max_length=MAX_NAME_LENGTH, verbose_name=gettext_lazy('name'))
    slug = NameSlugField(verbose_name=gettext_lazy('slug'))
    board_count = models.PositiveSmallIntegerField(null=True,
                                                   blank=True,
                                                   validators=[MinValueValidator(1)],
                                                   help_text=gettext_lazy('number of games to be played in this pool. Must be set for all pools except one in a round'),
                                                   verbose_name=gettext_lazy('board count'))
    power_assignment = models.CharField(max_length=1,
                                        blank=True,
                                        verbose_name=gettext_lazy('How powers are assigned'),
                                        choices=PowerAssignMethods.choices,
                                        help_text=gettext_lazy('overrides tournament setting if set'))
    determines_top_rankings = models.PositiveSmallIntegerField(null=True,
                                                               blank=True,
                                                               validators=[MinValueValidator(1)],
                                                               help_text=gettext_lazy('this specifies how many best rankings will come from the pool. For a top board pool where the pool winner wins the tournament, set this'),
                                                               verbose_name=gettext_lazy('determines top rankings'))
    game_score_multiplier = models.FloatField(null=True,
                                              blank=True,
                                              help_text=gettext_lazy('game score in this pool will be multiplied by this value, if specified'),
                                              verbose_name=gettext_lazy('game score multiplier'))
    # TODO Add more attributes, possibly including:
    # - seeding_ignores_previous_rounds
    # - power_assignment_ignores_previous_rounds
    # - seed_games (override Tournament setting) ?

    class Meta:
        ordering = ['-board_count']
        constraints = [
            models.UniqueConstraint(fields=['the_round', 'name'],
                                    name='unique_round_name'),
            models.UniqueConstraint(fields=['the_round', 'slug'],
                                    name='unique_round_slug'),
            models.CheckConstraint(check=Q(power_assignment='') | Q(power_assignment__in=PowerAssignMethods.values),
                                   name='%(class)s_power_assignment_valid'),
        ]
        verbose_name = gettext_lazy('pool')
        verbose_name_plural = gettext_lazy('pools')

    # TODO get_absolute_url() ?

    def __str__(self):
        return _(f'{self.the_round} {self.name}')

    def effective_power_assignment(self):
        """The PowerAssignMethods value for Games in this Pool"""
        if self.power_assignment:
            return self.power_assignment
        return self.the_round.tournament.power_assignment

    def clean(self):
        """
        Checks Pool attributes

        At most one Pool per Round with no board_count
        determines_top_rankings can only be set in a single Pool in the final Round,
        with board_count set, and cannot be higher than the number of players in the Pool
        Powers can only be assigned at the board if the software seeds the games.
        """
        if (self.power_assignment == PowerAssignMethods.AT_BOARD) and not self.the_round.tournament.seed_games:
            raise ValidationError({'power_assignment': _('Assigning powers at the board is not supported unless games are seeded')})
        if self.board_count is None:
            if self.the_round.pool_set.filter(board_count__isnull=True).exclude(pk=self.pk).exists():
                raise ValidationError({'board_count': _('A round may not have more than one pool without board_count set')})
        if self.determines_top_rankings:
            if not self.the_round.is_last():
                raise ValidationError({'determines_top_rankings': _('Only the final round of a tournament can determine the winner')})
            if self.the_round.pool_set.filter(determines_top_rankings__isnull=False).exclude(pk=self.pk).exists():
                raise ValidationError({'determines_top_rankings': _('A round may not have more than one pool with determines_top_rankings set')})
            if self.board_count is None:
                raise ValidationError({'determines_top_rankings': _('determines_top_rankings only makes sense if board_count is also set')})
            elif self.determines_top_rankings > (GreatPower.objects.count() * self.board_count):
                raise ValidationError({'determines_top_rankings': _('Not enough players in the pool')})


class GameManager(models.Manager):
    """Manager for game query patterns shared by forms and views."""

    def for_power_assignment(self):
        """Games in stable power-assignment order."""
        return self.get_queryset().order_by('name')


class Game(models.Model):
    """
    A single game of Diplomacy, within a Round
    """
    MAX_NAME_LENGTH = 20
    MAX_NOTES_LENGTH = 120

    name = models.CharField(max_length=MAX_NAME_LENGTH,
                            validators=[validate_game_name],
                            help_text=gettext_lazy(u'Must be unique within the tournament. No spaces'),
                            verbose_name=gettext_lazy('name'))
    started_at = models.DateTimeField(default=django_timezone.now,
                                      verbose_name=gettext_lazy('started at'))
    is_finished = models.BooleanField(default=False,
                                      verbose_name=gettext_lazy('is finished'))
    is_top_board = models.BooleanField(default=False,
                                       verbose_name=gettext_lazy('is top board'))
    the_round = models.ForeignKey(Round,
                                  verbose_name=gettext_lazy(u'round'),
                                  on_delete=models.CASCADE)
    pool = models.ForeignKey(Pool,
                             blank=True,
                             null=True,
                             on_delete=models.SET_NULL,
                             verbose_name=gettext_lazy('pool'))
    the_set = models.ForeignKey(GameSet,
                                verbose_name=gettext_lazy(u'set'),
                                on_delete=models.CASCADE)
    # Note that we don't check for a URL we can parse - any valid URL is fine
    external_url = models.URLField(blank=True,
                                   verbose_name=gettext_lazy('External site URL'),
                                   help_text=gettext_lazy('Will be included in board call emails and game page'))
    notes = models.CharField(max_length=MAX_NOTES_LENGTH,
                             blank=True,
                             help_text=gettext_lazy('Will be included in board call emails and game page'),
                             verbose_name=gettext_lazy('notes'))

    objects = GameManager()

    class Meta:
        ordering = ['name']
        verbose_name = gettext_lazy('game')
        verbose_name_plural = gettext_lazy('games')

    def __str__(self):
        return _('%(game)s at %(tourney)s') % {'game': self.name,
                                               'tourney': self.the_round.tournament}

    def save(self, *args, **kwargs):
        """
        Save the object to the database.

        Ensures that 1900 SC counts and ownership info exists.
        Ensures that S1901M image exists.
        If is_finished attribute may be changed, called Round.set_is_finished().
        """
        super().save(*args, **kwargs)

        # Auto-create 1900 SC counts (unless they already exist)
        # Auto-create SC Ownership (unless they already exist)
        with transaction.atomic():
            for power in GreatPower.objects.all():
                CentreCount.objects.update_or_create(power=power,
                                                     game=self,
                                                     year=FIRST_YEAR - 1,
                                                     defaults={'count': power.starting_centres})
                for sc in SupplyCentre.objects.filter(initial_owner=power):
                    SupplyCentreOwnership.objects.get_or_create(owner=power,
                                                                game=self,
                                                                year=FIRST_YEAR - 1,
                                                                sc=sc)

        # Auto-create S1901M image (if it doesn't exist)
        GameImage.objects.update_or_create(game=self,
                                           year=FIRST_YEAR,
                                           season=Seasons.SPRING,
                                           phase=Phases.MOVEMENT,
                                           defaults={'image': self.the_set.initial_image})

        # Some change may affect the is_finished attribute of the Round
        if ('update_fields' not in kwargs) or ('is_finished' in kwargs['update_fields']):
            self.the_round.set_is_finished()

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('game_detail',
                       args=[str(self.the_round.tournament.id), self.name])

    def clean(self):
        """
        Validate the object.

        Game names must be unique within the tournament.
        Game pool must be a Pool within the Round.
        """
        if Game.objects.filter(the_round__tournament=self.the_round.tournament,
                               name=self.name).exclude(pk=self.pk).exists():
            raise ValidationError({'name': _('Game names must be unique within the tournament')})
        if (self.pool is None) and self.the_round.pool_set.exists():
            raise ValidationError({'pool': _("Game must be assigned to one of the round's pools")})
        if (self.pool is not None) and (self.pool.the_round != self.the_round):
            raise ValidationError({'pool': _('Game pool is in the wrong round')})

    def backstabbr_game(self):
        """
        Returns a backstabbr.Game for the Game

        May raise backstabbr.InvalidGameUrl if self.external_url isn't a parseable backstabbr game page
        May raise backstabbr.BackstabbrNotAccessible if an error occurs reading the game from backstabbr
        """
        return backstabbr.Game(self.external_url)

    def webdiplomacy_game(self):
        """
        Returns a webdip.Game for the Game

        May raise webdip.InvalidGameUrl if self.external_url isn't a parseable webdiplomacy game page
        May raise webdip.WebDipNotAccessible if an error occurs reading the game from webdiplomacy
        """
        return webdip.Game(self.external_url)

    def assign_powers_from_prefs(self):
        """
        Assigns powers to the GamePlayers.

        The player with the lowest tournament score gets first choice,
        the player with the highest score gets whatever power nobody else wants.
        If players have the same score, they are ordered randomly.
        Raises PowerAlreadyAssigned if any GamePlayers already have assigned
        powers.
        """
        rank_to_gps = {}
        gps = self.gameplayer_set.select_related('player', 'power').order_by()
        # Find current tournament ranks (and scores)
        ranks = self.the_round.tournament.ranks_and_scores()
        # Check for any GamePlayer that already has a power assigned
        # and find the relevant player ranks
        for gp in gps:
            if gp.power:
                raise PowerAlreadyAssigned(str(gp) + ' is already assigned ' + str(gp.power))
            rank = ranks[gp.player][0]
            rank_to_gps.setdefault(rank, []).append(gp)
        # Starting from the lowest rank, work through the whole list
        for rank in sorted(rank_to_gps.keys(), reverse=True):
            # At each rank, order players randomly
            random.shuffle(rank_to_gps[rank])
            for gp in rank_to_gps[rank]:
                gp.set_power_from_prefs()

    def set_is_finished(self, year=None):
        """
        Set self.is_finished as appropriate

        Checks whether the Game has been soloed or drawn or the final_year has been reached.
        If so, sets is_finished to True.
        Should be called whenever CentreCounts for a year have been added.
        Year should be the most recent year for the Game, if known.
        If year is not provided, it will be derived.
        """
        year = year or self.final_year()
        if (self.soloing_power() is not None) or (self.passed_draw() is not None) or (year == self.the_round.final_year):
            self.is_finished = True
            self.save(update_fields=['is_finished'])

    def create_or_update_sc_counts_from_ownerships(self, year):
        """
        Call this after adding SupplyCentreOwnerships to create/update CentreCounts

        Ensures that there is one CentreCount for each power for the
        specified year, and that the values match those determined by
        looking at the SupplyCentreOwnerships for that year.
        Can raise SCOwnershipsNotFound.
        """
        all_scos = self.supplycentreownership_set.filter(year=year).order_by()
        if not all_scos.exists():
            raise SCOwnershipsNotFound(f'{year} of game {str(self)}')
        with transaction.atomic():
            for p in GreatPower.objects.all():
                CentreCount.objects.update_or_create(power=p,
                                                     game=self,
                                                     year=year,
                                                     defaults={'count': all_scos.filter(owner=p).count()})

    def compare_sc_counts_and_ownerships(self, year):
        """
        Check SupplyCentreOwnerships against CentreCounts

        Compares the SupplyCentreOwnerships and CentreCounts for the given
        game year.
        Returns a list of strings describing any issues.
        Can raise SCOwnershipsNotFound.
        """
        all_scos = self.supplycentreownership_set.filter(year=year).order_by()
        if not all_scos.exists():
            raise SCOwnershipsNotFound(f'{year} of game {str(self)}')
        retval = []
        for p in GreatPower.objects.all():
            sco_dots = all_scos.filter(owner=p).count()
            try:
                cc = CentreCount.objects.get(power=p,
                                             game=self,
                                             year=year)
            except CentreCount.DoesNotExist:
                retval.append(ngettext('Missing count of one centre for %(power)s',
                                       'Missing count of %(dots)d centres for %(power)s',
                                       sco_dots)
                              % {'dots': sco_dots,
                                 'power': p})
            else:
                if cc.count != sco_dots:
                    retval.append(ngettext('%(power)s owns one centre in %(year)d, but their centrecount is %(dots)d',
                                           '%(power)s owns %(sco_dots)d centres in %(year)d, but their centrecount is %(dots)d',
                                           sco_dots)
                                  % {'power': p,
                                     'year': year,
                                     'sco_dots': sco_dots,
                                     'dots': cc.count})
        return retval

    def _calc_scores(self):
        """
        Calculate the scores for the Game.

        Return value is a dict, indexed by power id, of scores.
        """
        system = self.the_round.game_scoring_system_obj()
        tgs = TournamentGameState(self)
        scores = system.scores(tgs)
        if (self.pool is None) or (self.pool.game_score_multiplier is None):
            return scores
        # Apply the multiplier
        multiplier = self.pool.game_score_multiplier
        return {player: score * multiplier for player, score in scores.items()}

    def scores(self):
        """
        Returns the Game scores.

        Return value is a dict, indexed by power id, of scores.
        """
        # If we have GamePlayers, and they have assigned powers,
        # we can just retrieve the scores from them
        gps = self.gameplayer_set.select_related('power').order_by('power')
        # Assume that if any GamePlayer has a power assigned, they all do
        if gps and gps.first().power:
            retval = {}
            for gp in gps:
                if gp.power:
                    retval[gp.power] = gp.score
            return retval
        return self._calc_scores()

    def update_scores(self, update_round=True):
        """
        Calculate Game scores and set the GamePlayer's score attributes

        Calculates the scores for the game using the specified ScoringSystem,
        and stores them in the GamePlayers. Always updates calculated_score.
        Also updates score if if was previously equal to calculated_score.
        Then calls the equivalent function for the Round this Game is in, unless update_round is False.
        """
        scores = self._calc_scores()
        gps = self.gameplayer_set.select_related('power').order_by()
        for gp in gps:
            if gp.power:
                _save_score(gp, scores[gp.power])
        if update_round:
            # Only the scores for this Game's players can have changed
            players = [gp.player for gp in gps]
            self.the_round.update_scores(players)

    def ranks(self):
        """
        Returns the ranks of all the powers.

        Dict, keyed by power id, of integer rankings (1 for first place,
        2 for second place, etc)
        """
        ranks_and_scores = add_ranks(self.scores())
        return {k: r for k, (r, s) in ranks_and_scores.items()}

    @property
    def is_dias(self):
        """
        Returns whether the game Draws must Include All Survivors
        """
        return self.the_round.dias

    def years_played(self):
        """
        Returns a list of years for which there are SC counts for this game
        """
        scs = self.centrecount_set.order_by('year')
        return sorted(list({sc.year for sc in scs}))

    def background(self, mask=MASK_ALL_BG):
        """
        Returns a list of strings that give background for the game
        """
        gps = self.gameplayer_set.select_related('power').order_by()
        results = []
        tournament = self.the_round.tournament
        is_league = tournament.is_league()
        event_kind = EventKinds.LEAGUE if is_league else EventKinds.TOURNAMENT
        for gp in gps:
            results += gp.player.background(gp.power,
                                            mask=mask,
                                            event_kind=event_kind)
        # Shuffle the resulting list
        random.shuffle(results)
        return results

    def passed_draw(self):
        """
        Returns either a DrawProposal if a draw vote passed, or None.
        """
        # Did a draw proposal pass ?
        try:
            return self.drawproposal_set.get(passed=True)
        except DrawProposal.DoesNotExist:
            return None

    def board_toppers(self):
        """
        Returns a list of CentreCounts for the current leader(s)
        """
        current_scs = self.centrecount_set.filter(year=self.final_year()).order_by('-count')
        max_scs = current_scs[0].count
        first = current_scs.filter(count=max_scs)
        return list(first)

    def neutrals(self, year=None):
        """How many neutral SCs are/were there ?"""
        year = year or self.final_year()
        scs = self.centrecount_set.filter(year=year).order_by()
        if not scs.exists():
            raise InvalidYear(year)
        return TOTAL_SCS - scs.aggregate(Sum('count'))['count__sum']

    def final_year(self):
        """
        Returns the last complete year of the game, whether the game is completed or ongoing
        """
        return self.centrecount_set.aggregate(Max('year'))['year__max']

    def soloing_power(self):
        """
        Returns either the GreatPower that soloed the game, or None
        """
        try:
            sc = self.centrecount_set.get(count__gte=WINNING_SCS)
        except CentreCount.DoesNotExist:
            return None
        return sc.power

    def survivors(self, year=None):
        """
        Returns a list of the CentreCounts for the surviving powers.

        If a year is provided, it returns a list of the powers that survived
        that whole year.
        If there is no CentreCount for a GreatPower for the specified year, the most
        recent one for previous years will be returned for that GreatPower.
        """
        scs = self.centrecount_set.order_by('year')
        if year is not None:
            scs = scs.filter(year__lte=year)
        result = []
        # Find the most recent CentreCount for each GreatPower
        for power in GreatPower.objects.all():
            power_scs = scs.filter(power=power)
            sc = power_scs.last()
            if sc.count > 0:
                result.append(sc)
        return result

    def effective_power_assignment(self):
        """The PowerAssignMethods value for this Game"""
        if self.pool:
            return self.pool.effective_power_assignment()
        return self.the_round.tournament.power_assignment

    def all_powers_assigned(self):
        """Returns True if every GamePlayer has been assigned a GreatPower"""
        return not self.gameplayer_set.filter(power__isnull=True).exists()

    def board_call_msg(self):
        """
        The Game name, players, and powers as a message

        Returns a message listing the game name, players, and powers,
        suitable for sending by email or posting to discord.
        """
        game_text = _('Board %(game)s:\n') % {'game': self.name}
        if self.external_url:
            game_text += ' ' + self.external_url + '\n'
        if self.notes:
            game_text += ' ' + self.notes + '\n'
        tournament = self.the_round.tournament
        include_backstabbr = tournament.is_virtual
        backstabbr_by_player_id = {}
        if include_backstabbr:
            player_ids = self.gameplayer_set.values_list('player_id', flat=True)
            backstabbr_by_player_id = dict(
                TournamentPlayer.objects.filter(tournament=tournament,
                                                player_id__in=player_ids).values_list('player_id',
                                                                                       'backstabbr_username')
            )

        for gp in self.gameplayer_set.order_by('power').select_related('player', 'power'):
            game_text += f' {gp.power or _("Power TBD")}: {gp.player}'
            if include_backstabbr:
                bs_un = backstabbr_by_player_id.get(gp.player_id, '')
                if bs_un:
                    game_text += f' ({bs_un})\n'
                else:
                    game_text += '\n'
            else:
                game_text += '\n'
        return game_text

    def result_str(self, include_game_name=False):
        """
        Returns a string representing the game result, if any, or None

        Powers without an assigned player are identified by the power alone.
        """
        if include_game_name:
            gn_str = f' {self.name}'
        else:
            gn_str = ''
        players = {gp.power_id: gp.player
                   for gp in self.gameplayer_set.filter(power__isnull=False).select_related('player')}

        def label(power):
            return power_str(power, players.get(power.id))

        # Did a draw proposal pass ?
        draw = self.passed_draw()
        if draw:
            powers = draw.powers()
            winners = [label(power) for power in powers]
            if len(powers) == 1:
                return _('Game%(game)s conceded to %(player)s') % {'game': gn_str,
                                                                   'player': winners[0]}
            return _('Vote passed to end game%(game)s as a %(n)d-way draw between %(players)s') % {'game': gn_str,
                                                                                                    'n': len(powers),
                                                                                                    'players': ', '.join(winners)}
        # Did a power reach 18 (or more) centres ?
        soloing_power = self.soloing_power()
        if soloing_power:
            dots = self.centrecount_set.filter(power=soloing_power).order_by('-year').first().count
            return _('Game%(game)s won by %(player)s with %(dots)d centres') % {'game': gn_str,
                                                                                'player': label(soloing_power),
                                                                                'dots': dots}
        # TODO Did the game get to the fixed endpoint ?
        if self.is_finished:
            toppers = self.board_toppers()
            first_str = ', '.join([label(scs.power) for scs in toppers])
            return _(u'Game%(game)s ended. Board top is %(top)d centres, for %(player)s') % {'game': gn_str,
                                                                                             'top': toppers[0].count,
                                                                                             'player': first_str}
        # Then it seems to be ongoing
        return None


class SupplyCentreOwnership(models.Model):
    """
    Used to track ownership of SupplyCentres through a Game

    Record of which GreatPower owned a given SupplyCentre
    at the end of a particular game year in a Game.
    """
    game = models.ForeignKey(Game,
                             on_delete=models.CASCADE,
                             verbose_name=gettext_lazy('game'))
    year = models.PositiveSmallIntegerField(validators=[validate_year_including_start],
                                            verbose_name=gettext_lazy('year'))
    sc = models.ForeignKey(SupplyCentre,
                           on_delete=models.CASCADE,
                           verbose_name=gettext_lazy('sc'))
    owner = models.ForeignKey(GreatPower,
                              on_delete=models.CASCADE,
                              verbose_name=gettext_lazy('owner'))

    class Meta:
        constraints = [
            models.CheckConstraint(check=Q(year__gte=FIRST_YEAR-1),
                                   name='%(class)s_year_valid'),
            models.UniqueConstraint(fields=['sc', 'game', 'year'],
                                    name='unique_sc_game_year'),
        ]
        verbose_name = gettext_lazy('supply centre ownership')
        verbose_name_plural = gettext_lazy('supply centre ownerships')

    def __str__(self):
        return _("%(dot)s in %(game)s was owned by %(power)s at the end of %(year)d") % {'dot': self.sc,
                                                                                         'game': self.game,
                                                                                         'power': self.owner,
                                                                                         'year': self.year}


class DPPassedField(models.BooleanField):
    """If counts are recorded, derive passed from votes_in_favour and survivor count """
    description = "Set to True if the model's votes_in_favour equals the number of surviving powers"

    def pre_save(self, model_instance, add):
        val = super().pre_save(model_instance, add)
        if model_instance.game.the_round.tournament.draw_secrecy == DrawSecrecy.COUNTS:
            survivors = len(model_instance.game.survivors(model_instance.year - 1))
            if model_instance.votes_in_favour:
                # Votes must be unanimous
                val = (model_instance.votes_in_favour == survivors)
                setattr(model_instance, self.attname, val)
        return val


class DrawProposal(models.Model):
    """
    A single draw or concession proposal in a game
    """
    game = models.ForeignKey(Game,
                             on_delete=models.CASCADE,
                             verbose_name=gettext_lazy('game'))
    year = models.PositiveSmallIntegerField(validators=[validate_year],
                                            verbose_name=gettext_lazy('year'))
    season = models.CharField(max_length=1,
                              choices=Seasons.choices,
                              verbose_name=gettext_lazy('season'))
    passed = DPPassedField(blank=True, null=True, verbose_name=gettext_lazy('passed'))
    proposer = models.ForeignKey(GreatPower,
                                 blank=True,
                                 null=True,
                                 related_name='+',
                                 on_delete=models.CASCADE,
                                 verbose_name=gettext_lazy('proposer'))
    drawing_powers = models.ManyToManyField(GreatPower,
                                            related_name='+',
                                            verbose_name=gettext_lazy('drawing powers'))
    votes_in_favour = models.PositiveSmallIntegerField(blank=True,
                                                       null=True,
                                                       validators=[MinValueValidator(0),
                                                                   validate_max_greatpowers],
                                                       verbose_name=gettext_lazy('votes in favour'))

    class Meta:
        constraints = [
            models.CheckConstraint(check=Q(year__gte=FIRST_YEAR),
                                   name='%(class)s_year_valid'),
            models.CheckConstraint(check=Q(season__in=Seasons.values),
                                   name='%(class)s_season_valid'),
            models.UniqueConstraint(fields=['game'],
                                    condition=models.Q(passed=True),
                                    name='only one passed'),
        ]
        verbose_name = gettext_lazy('draw proposal')
        verbose_name_plural = gettext_lazy('draw proposals')

    def __str__(self):
        return f'{self.game} {self.year}{self.season}'

    def clean(self):
        """
        Validate the object.

        Game must not yet have been won.
        Only living powers get to vote.
        Only one DrawProposal for a given Game can be successful.
        A successful DrawProposal for a Game cannot happen prior to any
        CentreCount.
        Dead powers cannot be included.
        If the Tournament has its draw_secrecy attribute set to SECRET,
        the passed attribute must be set.
        If the Tournament has its draw_secrecy attribute set to COUNTS,
        the votes_in_favour attribute must be set.
        """
        final_year = self.game.final_year()
        if self.game.soloing_power() and (final_year <= self.year):
            raise ValidationError(_(u'Game was soloed in %(year)d'),
                                  params={'year': final_year})
        # Figure out how many powers are still alive
        survivors = len(self.game.survivors(self.year - 1))
        if self.votes_in_favour and (self.votes_in_favour > survivors):
            raise ValidationError({'votes_in_favour': _(u'%(voters)d voters exceeds %(survivors)d surviving powers')},
                                  params={'voters': self.votes_in_favour,
                                          'survivors': survivors})
        # Only one successful draw proposal
        if self.passed or (self.votes_in_favour == survivors):
            try:
                p = DrawProposal.objects.get(game=self.game,
                                             passed=True)
                if p != self:
                    raise ValidationError(_(u'Game already has a successful draw proposal'),
                                          code='duplicate_successful_draw_proposal',
                                          params={'existing_proposal_id': p.pk,
                                                  'game_id': self.game_id})
            except DrawProposal.DoesNotExist:
                pass
        # No successful proposal prior to the latest SC count
        if (self.passed or
            (self.votes_in_favour == survivors)) and (self.year <= final_year):
            raise ValidationError(_(u'Game already has a centre count for %(year)d'),
                                  params={'year': final_year})
        # No dead powers included
        # We can only use drawing_powers after the pk has been set
        if self.pk is not None:
            # If DIAS, all alive powers must be included
            dias = self.game.is_dias
            # Get the most recent CentreCounts before the DrawProposal
            scs = self.game.centrecount_set.order_by('year').filter(year__lt=self.year)
            # We will always have at least the 1900 CentreCounts, and DrawProposal.year must be >= 1901
            scs = scs.filter(year=scs.last().year)
            for sc in scs:
                if self.drawing_powers.filter(pk=sc.power.pk).exists():
                    if sc.count == 0:
                        raise ValidationError({'drawing_powers': _(u'Dead power %(power)s included in proposal')},
                                              params={'power': sc.power})
                else:
                    if dias and sc.count > 0:
                        raise ValidationError({'drawing_powers': _(u'Missing alive power %(power)s in DIAS game')},
                                              params={'power': sc.power})
        # Ensure that either passed or votes_in_favour, as appropriate, are set
        if self.game.the_round.tournament.draw_secrecy == DrawSecrecy.SECRET:
            if self.passed is None:
                raise ValidationError({'passed': _('Passed needs a value')})
        elif self.game.the_round.tournament.draw_secrecy == DrawSecrecy.COUNTS:
            if self.votes_in_favour is None:
                raise ValidationError({'votes_in_favour': _('Votes_in_favour needs a value')})
        else:
            raise AssertionError(f'Tournament draw secrecy has an unexpected value {self.game.the_round.tournament.draw_secrecy}')

    def draw_size(self):
        """
        Returns the number of powers included in the DrawProposal.
        """
        return self.drawing_powers.count()

    def powers(self):
        """
        Returns a list of powers included in the draw proposal.
        """
        return list(self.drawing_powers.all())

    def power_is_part(self, power):
        """
        Returns a Boolean indicating whether the specified power is included.
        """
        return self.drawing_powers.filter(pk=power.pk).exists()

    def votes_against(self):
        """
        Returns the number of votes against the draw proposal.
        """
        # Get the most recent CentreCounts before the DrawProposal
        survivors = len(self.game.survivors(year=self.year - 1))
        try:
            return survivors - self.votes_in_favour
        except TypeError as e:
            raise TypeError(_('This DrawProposal only has pass/fail, not vote counts')) from e


class RoundPlayer(models.Model):
    """
    A person who played a round in a tournament
    """
    player = models.ForeignKey(Player,
                               on_delete=models.CASCADE,
                               verbose_name=gettext_lazy('player'))
    the_round = models.ForeignKey(Round,
                                  verbose_name=gettext_lazy(u'round'),
                                  on_delete=models.CASCADE)
    pool = models.ForeignKey(Pool,
                             blank=True,
                             null=True,
                             on_delete=models.SET_NULL,
                             verbose_name=gettext_lazy('pool'))
    standby = models.BooleanField(default=False,
                                  help_text=gettext_lazy('check if the player would prefer not to play this round'),
                                  verbose_name=gettext_lazy('standby'))
    # This score is only used if either:
    #  - the tournament scoring system needs round scores or
    #  - there's a sitting-out bonus
    # Otherwise it will always be zero and should never be used or seen
    score = models.FloatField(default=0.0,
                              help_text=gettext_lazy("If the tournament doesn't use round scores, this stores any sitting-out bonus for the round"),
                              verbose_name=gettext_lazy('score'))
    score_dropped = models.BooleanField(default=False,
                                        help_text=gettext_lazy('Set if this score does not contribute towards the tournament score'),
                                        verbose_name=gettext_lazy('score dropped'))
    calculated_score = models.FloatField(default=0.0,
                                         help_text=gettext_lazy('Score as calculated by the system'),
                                         verbose_name=gettext_lazy('calculated score'))
    game_count = models.PositiveIntegerField(default=1,
                                             help_text=gettext_lazy('number of games to play this round'),
                                             verbose_name=gettext_lazy('game count'))
    sandboxer = models.BooleanField(default=False,
                                    help_text=gettext_lazy('set if the player is willing to record a game this round'),
                                    verbose_name=gettext_lazy('sandboxer'))
    # This attribute records the player's tournament score after this round
    # If the round is still in progress, it represents the "if all games ended now" score
    tournament_score = models.FloatField(default=0.0,
                                         help_text=gettext_lazy('Tournament score after the round'),
                                         verbose_name=gettext_lazy('tournament score'))

    class Meta:
        ordering = ['player', 'the_round__start']
        constraints = [
            models.UniqueConstraint(fields=['player', 'the_round'],
                                    name='unique_player_round'),
        ]
        verbose_name = gettext_lazy('round player')
        verbose_name_plural = gettext_lazy('round players')

    def __str__(self):
        return _(u'%(player)s in %(round)s') % {'player': self.player,
                                                'round': self.the_round}

    def clean(self):
        """
        Validate the object.

        There must already be a corresponding TournamentPlayer.
        RoundPlayer pool must be a Pool within the Round.
        """
        t = self.the_round.tournament
        if not self.player.tournamentplayer_set.filter(tournament=t).exists():
            raise ValidationError({'player': _(u'Player is not yet in the tournament')})
        if (self.pool is None) and self.the_round.pool_set.exists():
            raise ValidationError({'pool': _("RoundPlayer must be assigned to one of the round's pools")})
        if (self.pool is not None) and (self.pool.the_round != self.the_round):
            raise ValidationError({'pool': _('RoundPlayer pool is in the wrong round')})

    def score_is_final(self):
        """
        Can self.score change?

        Returns True if the score attribute represents the final score for the RoundPlayer,
        False if it is the "if all games ended now" score.
        """
        if not self.the_round.tournament.tournament_scoring_system_obj().uses_round_scores:
            # Can only be a sitting-out bonus, which is fixed once the round has started
            return self.the_round.is_finished or self.the_round.in_progress()
        if self.the_round.is_finished:
            return True
        # If any of this player's game scores aren't final, the round score isn't final
        for gp in self.gameplayers():
            if not gp.score_is_final():
                return False
        return True

    def tournamentplayer(self):
        """
        Returns the TournamentPlayer corresponding to this RoundPlayer.
        """
        return self.player.tournamentplayer_set.get(tournament=self.the_round.tournament)

    def gameplayers(self):
        """
        Returns a QuerySet for the corresponding GamePlayers.
        """
        return self.player.gameplayer_set.filter(game__the_round=self.the_round).distinct()


@receiver(post_delete, sender=RoundPlayer)
def _update_scores_after_roundplayer_delete(sender, instance, **kwargs):
    """Keep tournament scores in sync when RoundPlayers are deleted via QuerySet.delete()."""
    if instance.score != 0.0:
        try:
            instance.tournamentplayer()
        except TournamentPlayer.DoesNotExist:
            # Don't do anything if the player is no longer in the tournament
            pass
        else:
            instance.the_round.tournament.update_scores([instance.player])


class GamePlayer(models.Model):
    """
    A person who played a Great Power in a Game
    """
    player = models.ForeignKey(Player,
                               on_delete=models.CASCADE,
                               verbose_name=gettext_lazy('player'))
    game = models.ForeignKey(Game,
                             on_delete=models.CASCADE,
                             verbose_name=gettext_lazy('game'))
    power = models.ForeignKey(GreatPower,
                              null=True,
                              blank=True,
                              related_name='+',
                              on_delete=models.CASCADE,
                              verbose_name=gettext_lazy('power'))
    tie_break_rank = models.PositiveSmallIntegerField(blank=True,
                                                      null=True,
                                                      validators=[MinValueValidator(1)],
                                                      help_text=gettext_lazy("If all players have the same score, what rank does this player get?"),
                                                      verbose_name=gettext_lazy('tie break rank'))
    score = models.FloatField(default=0.0,
                              help_text=gettext_lazy("Player's score for this game"),
                              verbose_name=gettext_lazy('score'))
    score_dropped = models.BooleanField(default=False,
                                        help_text=gettext_lazy('Set if this score does not contribute towards the round score'),
                                        verbose_name=gettext_lazy('score dropped'))
    calculated_score = models.FloatField(default=0.0,
                                         help_text=gettext_lazy('Score as calculated by the system'),
                                         verbose_name=gettext_lazy('calculated score'))
    after_action_report = models.TextField(blank=True,
                                           help_text=gettext_lazy("This player's account of the game"),
                                           verbose_name=gettext_lazy('after action report'))

    class Meta:
        ordering = ['game', 'power']
        constraints = [
            models.UniqueConstraint(fields=['player', 'game'],
                                    name='unique_player_game'),
            models.UniqueConstraint(fields=['power', 'game'],
                                    name='unique_power_game'),
            models.UniqueConstraint(fields=['game', 'tie_break_rank'],
                                    name='unique_game_tie_break'),
        ]
        verbose_name = gettext_lazy('game player')
        verbose_name_plural = gettext_lazy('game players')

    def __str__(self):
        if self.power:
            return _('%(player)s as %(power)s in %(game)s') % {'game': self.game,
                                                               'player': self.player,
                                                               'power': self.power}
        return _('%(player)s in %(game)s Power TBD') % {'game': self.game,
                                                        'player': self.player}

    def clean(self):
        """
        Validate the object.

        There must already be a corresponding TournamentPlayer.
        tie_break_rank only allowed for top boards.
        """
        # Player should already be in the tournament
        t = self.game.the_round.tournament
        if not self.player.tournamentplayer_set.filter(tournament=t).exists():
            raise ValidationError({'player': _(u'Player is not yet in the tournament')})
        if (self.tie_break_rank is not None) and not self.game.is_top_board:
            raise ValidationError({'tie_break_rank': _('Game is not a top board')})

    def team(self):
        """
        Returns the Team the player is playing for in this Game, or None.
        """
        if not self.game.the_round.is_team_round:
            return None
        try:
            return self.player.team_set.get(tournament=self.game.the_round.tournament)
        except Team.DoesNotExist:
            pass
        return None

    def score_is_final(self):
        """
        Can self.score change?

        Returns True if the score attribute represents the final score for the GamePlayer,
        False if it is the "if the game ended now" score.
        """
        if self.game.is_finished:
            return True
        # Game is ongoing - is the player alive?
        if self.elimination_year():
            return not self.game.the_round.game_scoring_system_obj().dead_score_can_change
        return False

    def is_best_country(self):
        """
        Returns True if this GamePlayer is the best result for this power (so far)
        """
        if not self.power:
            return False
        # Check all the other players of this power in the tournament
        t = self.game.the_round.tournament
        gps = GamePlayer.objects.filter(power=self.power,
                        game__the_round__tournament=t).select_related('player')
        if self.tournamentplayer().unranked:
            # If there are ranked GamePlayers of the same power,
            # they will rank ahead of this GamePlayer.
            # If they're all unranked, fall through to compare scores/dots
            tps = t.tournamentplayer_set.filter(unranked=False).order_by()
            for gp in gps:
                if tps.filter(player=gp.player).exists():
                    return False
        if self.game.the_round.tournament.best_country_criterion == BestCountryCriteria.SCORE:
            gp = gps.order_by('-score').first()
            if gp.score > self.score:
                return False
            if (gp.score == self.score) and (gp.final_sc_count() > self.final_sc_count()):
                return False
        else:
            gp = sorted(gps, key=lambda gp: gp.final_sc_count(), reverse=True)[0]
            gp_dots = gp.final_sc_count()
            self_dots = self.final_sc_count()
            if gp_dots > self_dots:
                return False
            if (gp_dots == self_dots) and (gp.score > self.score):
                return False
        return True

    def roundplayer(self):
        """
        Returns the RoundPlayer corresponding to this GamePlayer.
        """
        return self.player.roundplayer_set.get(the_round=self.game.the_round)

    def tournamentplayer(self):
        """
        Returns the TournamentPlayer corresponding to this GamePlayer.
        """
        return self.player.tournamentplayer_set.get(tournament=self.game.the_round.tournament)

    def preferences(self):
        """
        Returns the current Preferences for this player, if any, ordered highest-to-lowest.
        """
        return self.tournamentplayer().preference_set.all()

    def elimination_year(self):
        """
        Year in which the player was eliminated, or None.
        """
        sc = self.game.centrecount_set.filter(power=self.power,
                                              count=0).order_by('year').first()
        if not sc:
            return None
        return sc.year

    def final_sc_count(self):
        """
        Number of SupplyCentres held at the end of the Game, or currently if the Game is still ongoing.
        """
        return self.game.centrecount_set.filter(power=self.power).order_by('year').last().count

    def set_power_from_prefs(self):
        """
        Set self.power to the preferred GreatPower still available

        Set the power attribute from the highest-ranked unassigned power
        in the player's priority list for the tournament.
        """
        prefs = self.preferences()
        gps = self.game.gameplayer_set.order_by()
        for p in prefs:
            if gps.filter(power=p.power).exists():
                # This power is already taken - on to the next
                continue
            # Found a power that isn't taken
            self.power = p.power
            break
        if self.power is None:
            # No preferences left, so pick a power at random from the unassigned ones
            used_powers = [gp.power for gp in gps.filter(power__isnull=False)]
            free_powers = list(GreatPower.objects.all())
            for p in used_powers:
                free_powers.remove(p)
            random.shuffle(free_powers)
            self.power = free_powers[0]
        assert self.power is not None
        self.save(update_fields=['power'])

    def result_str_long(self):
        """
        Wrapper for result_str with both parameters set to True, for use by template code.

        Returned string includes an HTML <a> link to the game details page,
        so use the safe filter.
        """
        return self.result_str(include_power=True, include_game_name=True)

    def result_str(self, include_power=False, include_game_name=False):
        """
        Return the result of the Game from this GamePlayer's perspective.

        If the Game is ongoing, this will be the result if the game ended now.
        Returned string includes an HTML <a> link to the game details page,
        if include_game_name=True.
        """
        if not self.power:
            return ''
        g = self.game
        cc_set = g.centrecount_set.order_by()
        power_cc_set = cc_set.filter(power=self.power)
        # Final CentreCount for this player in this game
        final_sc = power_cc_set.order_by('-year').first()
        if final_sc.count == 0:
            # We need to look back to find the first CentreCount with no dots
            final_sc = power_cc_set.filter(count=0).order_by('year').first()
            if include_power:
                gs = _('Eliminated as %(power)s in %(year)d') % {'year': final_sc.year,
                                                                 'power': _(self.power.name)}
            else:
                gs = _('Eliminated in %(year)d') % {'year': final_sc.year}
        else:
            # Final year of the game as a whole
            final_year = cc_set.order_by('-year').first().year
            # Was the game soloed ?
            soloing_power = g.soloing_power()
            if self.power == soloing_power:
                if include_power:
                    gs = ngettext('Solo as %(power)s with %(dots)d centre in %(year)d',
                                  'Solo as %(power)s with %(dots)d centres in %(year)d',
                                  final_sc.count) % {'year': final_year,
                                                     'power': _(self.power.name),
                                                     'dots': final_sc.count}
                else:
                    gs = ngettext('Solo with %(dots)d centre in %(year)d',
                                  'Solo with %(dots)d centres in %(year)d',
                                  final_sc.count) % {'year': final_year,
                                                     'dots': final_sc.count}
            elif soloing_power is not None:
                if include_power:
                    gs = ngettext('Loss as %(power)s with %(dots)d centre in %(year)d',
                                  'Loss as %(power)s with %(dots)d centres in %(year)d',
                                  final_sc.count) % {'year': final_sc.year,
                                                     'power': _(self.power.name),
                                                     'dots': final_sc.count}
                else:
                    gs = ngettext('Loss with %(dots)d centre in %(year)d',
                                  'Loss with %(dots)d centres in %(year)d',
                                  final_sc.count) % {'year': final_sc.year,
                                                     'dots': final_sc.count}
            else:
                # Did a draw vote pass ?
                res = g.passed_draw()
                if res:
                    if self.power in res.powers():
                        if include_power:
                            gs = ngettext('%(n)d-way draw as %(power)s with %(dots)d centre in %(year)d',
                                          '%(n)d-way draw as %(power)s with %(dots)d centres in %(year)d',
                                          final_sc.count) % {'n': res.draw_size(),
                                                             'power': _(self.power.name),
                                                             'dots': final_sc.count,
                                                             'year': final_year}
                        else:
                            gs = ngettext('%(n)d-way draw with %(dots)d centre in %(year)d',
                                          '%(n)d-way draw with %(dots)d centres in %(year)d',
                                          final_sc.count) % {'n': res.draw_size(),
                                                             'dots': final_sc.count,
                                                             'year': final_year}
                    else:
                        if include_power:
                            gs = ngettext('Loss as %(power)s with %(dots)d centre in %(year)d',
                                          'Loss as %(power)s with %(dots)d centres in %(year)d',
                                          final_sc.count) % {'year': final_sc.year,
                                                             'power': _(self.power.name),
                                                             'dots': final_sc.count}
                        else:
                            gs = ngettext('Loss with %(dots)d centre in %(year)d',
                                          'Loss with %(dots)d centres in %(year)d',
                                          final_sc.count) % {'year': final_sc.year,
                                                             'dots': final_sc.count}
                else:
                    # Game is either ongoing or reached a timed end
                    # Is this power topping the board?
                    final_sc_set = cc_set.filter(year=final_sc.year).order_by('-count')
                    topper_dots = final_sc_set.first().count
                    if final_sc.count == topper_dots:
                        topper_count = final_sc_set.filter(count=topper_dots).count()
                        topper_str = ngettext(' (board top)',
                                              ' (%(n)d-way tied board top)',
                                              topper_count) % {'n': topper_count}
                    else:
                        topper_str = ''
                    if include_power:
                        gs = ngettext('%(dots)d centre%(topper)s as %(power)s in %(year)d',
                                      '%(dots)d centres%(topper)s as %(power)s in %(year)d',
                                      final_sc.count) % {'year': final_sc.year,
                                                         'power': _(self.power.name),
                                                         'topper': topper_str,
                                                         'dots': final_sc.count}
                    else:
                        gs = ngettext('%(dots)d centre%(topper)s in %(year)d',
                                      '%(dots)d centres%(topper)s in %(year)d',
                                      final_sc.count) % {'year': final_sc.year,
                                                         'topper': topper_str,
                                                         'dots': final_sc.count}
        # game name and link
        if include_game_name:
            gs += _(' in <a href="%(url)s">%(game)s</a>') % {'game': g.name,
                                                             'url': g.get_absolute_url()}
            # Additional info
            if g.is_top_board:
                gs += _(' [Top Board]')
            if not g.is_finished:
                gs += _(' [Ongoing]')
        return gs

    def get_aar_url(self):
        """Returns the canonical URL for the object."""
        return reverse('aar', args=[str(self.game.the_round.tournament.id),
                                    self.game.name,
                                    self.player_id])


class GameImage(models.Model):
    """
    An image depicting a Game at a certain point.

    The year, season, and phase together indicate the phase that is about to
    be played.
    """
    game = models.ForeignKey(Game,
                             on_delete=models.CASCADE,
                             verbose_name=gettext_lazy('game'))
    year = models.PositiveSmallIntegerField(validators=[validate_year],
                                            verbose_name=gettext_lazy('year'))
    season = models.CharField(max_length=1,
                              choices=Seasons.choices,
                              default=Seasons.SPRING,
                              verbose_name=gettext_lazy('season'))
    phase = models.CharField(max_length=1,
                             choices=Phases.choices,
                             default=Phases.MOVEMENT,
                             verbose_name=gettext_lazy('phase'))
    image = models.ImageField(upload_to=game_image_location,
                              verbose_name=gettext_lazy('image'))

    class Meta:
        constraints = [
            models.CheckConstraint(check=Q(year__gte=FIRST_YEAR),
                                   name='%(class)s_year_valid'),
            models.CheckConstraint(check=Q(season__in=Seasons.values),
                                   name='%(class)s_season_valid'),
            models.CheckConstraint(check=Q(phase__in=Phases.values),
                                   name='%(class)s_phase_valid'),
            models.UniqueConstraint(fields=['game', 'year', 'season', 'phase'],
                                    name='unique_game_year_season_phase'),
            models.CheckConstraint(check=~(Q(season=Seasons.SPRING) & Q(phase=Phases.ADJUSTMENTS)),
                                   name="phase_season_combo_valid"),
        ]
        verbose_name = gettext_lazy('game image')
        verbose_name_plural = gettext_lazy('game images')

    def __str__(self):
        return _(u'%(game)s %(turn)s image') % {'game': self.game,
                                                'turn': self.turn_str()}

    def get_absolute_url(self):
        """Returns the canonical URL for the object."""
        return reverse('game_image', args=[str(self.game.the_round.tournament.id),
                                           self.game.name,
                                           self.turn_str()])

    def turn_str(self):
        """
        Short string version of season/year/phase

        e.g. 'S1901M'
        """
        return f'{self.season}{self.year}{PHASE_STR[self.phase]}'


class CentreCount(models.Model):
    """
    The number of centres owned by one power at the end of a given game year
    """
    power = models.ForeignKey(GreatPower,
                              related_name='+',
                              on_delete=models.CASCADE,
                              verbose_name=gettext_lazy('power'))
    game = models.ForeignKey(Game,
                             on_delete=models.CASCADE,
                             verbose_name=gettext_lazy('game'))
    year = models.PositiveSmallIntegerField(validators=[validate_year_including_start],
                                            verbose_name=gettext_lazy('year'))
    count = models.PositiveSmallIntegerField(validators=[validate_max_supplycentres],
                                             verbose_name=gettext_lazy('count'))

    class Meta:
        constraints = [
            models.CheckConstraint(check=Q(year__gte=FIRST_YEAR-1),
                                   name='%(class)s_year_valid'),
            models.CheckConstraint(check=Q(count__lte=TOTAL_SCS),
                                   name='%(class)s_count_valid'),
            models.UniqueConstraint(fields=['power', 'game', 'year'],
                                    name='unique_power_game_year'),
        ]
        ordering = ['game', 'year']
        verbose_name = gettext_lazy('centre count')
        verbose_name_plural = gettext_lazy('centre counts')

    def __str__(self):
        return f'{self.game} {self.year} {_(self.power.abbreviation)}'

    def clean(self):
        """
        Validate the object.

        The year attribute must pre-date the Round's final_year attribute,
        if any.
        The count attribute cannot be more than double that for the same power
        in the previous year.
        If the count for this power for any previous year was zero,
        the count attribute must be zero.
        """
        # Is this for a year that is supposed to be played ?
        final_year = self.game.the_round.final_year
        if final_year and self.year > final_year:
            raise ValidationError({'year': _(u'Games in this round end with %(year)d')},
                                  params={'year': final_year})
        # Not possible to more than double your count in one year
        # or to recover from an elimination
        try:
            prev = CentreCount.objects.get(power=self.power,
                                           game=self.game,
                                           year=self.year - 1)
        except CentreCount.DoesNotExist:
            # We're either missing a year, or this is the first year - let that go
            return
        if (prev.count == 0) and (self.count > 0):
            raise ValidationError({'count': _(u'SC count for a power cannot increase from zero')})
        if self.count > 2 * prev.count:
            raise ValidationError({'count': _(u'SC count for a power cannot more than double in a year')})
