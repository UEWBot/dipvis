# Diplomacy Tournament Visualiser
# Copyright (C) 2014, 2016-2019 Chris Brand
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
Tournament Views for the Diplomacy Tournament Visualiser.
"""

import csv
import io
from io import StringIO

import matplotlib.figure as figure
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker

from django.contrib.admin.models import ADDITION, CHANGE
from django.contrib import messages
from django.contrib.auth.decorators import permission_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.forms import modelformset_factory
from django.forms.formsets import formset_factory
from django.http import (Http404, HttpResponse, HttpResponseRedirect,
                         JsonResponse)
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext as _, ngettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from tournament.diplomacy import GameSet, GreatPower
from tournament.email import send_roll_call_emails, warn_about_failed_emails
from tournament.audit import log_form_action, log_formset_actions, log_objects_action, log_objects_change
from tournament.forms import (AwardRecipientFormSet,
                              BasePlayerRoundScoreFormset,
                              BaseTeamsFormset, EnableCheckInForm,
                              HandicapForm, PlayerRoundScoreForm, PrefsForm,
                              SeederBiasForm, TeamForm, TeamRankOverrideForm,
                              TournamentPlayerRankOverrideForm)
from tournament.models import (GamePlayer, InvalidPreferenceList, RoundPlayer,
                               SeederBias, Team, Tournament,
                               TournamentPlayer)
from tournament.news import news


# Redirect times are specified in seconds
REFRESH_TIME = 60
TOURNAMENTS_PER_PAGE = 25


@require_safe
def tournament_index(request):
    """Display a list of tournaments"""
    # We actually retrieve two separate lists, one of all published tournaments (visible to all)
    finished_list = Tournament.objects.filter(is_published=True, is_finished=False).order_by('end_date')
    unfinished_list = Tournament.objects.filter(is_published=True, is_finished=True).order_by('-start_date')
    main_list = list(finished_list) + list(unfinished_list)
    # and a second list of unpublished tournaments visible to the current user
    if request.user.is_superuser:
        # All unpublished tournaments
        unpublished_list = Tournament.objects.filter(is_published=False).order_by('is_finished', 'end_date')
    elif request.user.is_active:
        # All unpublished tournaments where the current user is listed as a manager
        unpublished_list = request.user.tournament_set.filter(is_published=False).order_by('is_finished', 'end_date')
    else:
        # None at all
        unpublished_list = Tournament.objects.none()
    paginator = Paginator(main_list, TOURNAMENTS_PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page'))
    context = {'tournament_list': page_obj.object_list,
               'page_obj': page_obj,
               'unpublished_list': unpublished_list}
    return render(request, 'tournaments/index.html', context)


def get_visible_tournament_or_404(pk, user):
    """
    Get the specified Tournament object, if it exists and is visible to the user.

    If it doesn't exist or isn't visible, raise Http404.
    """
    t = get_object_or_404(Tournament, pk=pk)
    if t.can_be_viewed_by(user):
        return t
    raise Http404


def get_modifiable_tournament_or_404(pk, user):
    """
    Get the specified Tournament object, if it exists, is visible to the user and editable.

    If it doesn't exist or isn't editable, raise Http404.
    """
    t = get_visible_tournament_or_404(pk, user)
    if t.can_be_changed_by(user):
        return t
    raise Http404


def get_scores_visible_tournament_or_404(pk, user):
    """
    Get the specified Tournament object, if it exists and the user can see it and its scores.

    If it doesn't exist, or the user can't see it or its scores, raise Http404.
    """
    t = get_visible_tournament_or_404(pk, user)
    if t.scores_visible_to(user):
        return t
    raise Http404


# Tournament views

@require_safe
def tournament_simple(request, tournament_id, template, context={}):
    """Just render the specified template with the tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    context['tournament'] = t
    return render(request, f'tournaments/{template}.html', context)


@require_safe
def tournament_ticker(request, tournament_id):
    """Redirect to the news ticker if the current round has games, otherwise to the background ticker"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    r = t.current_round()
    if r and r.game_set.exists():
        return HttpResponseRedirect(reverse('tournament_news_ticker', args=(t.id,)))
    return HttpResponseRedirect(reverse('tournament_background_ticker', args=(t.id,)))


@require_safe
def tournament_scores(request,
                      tournament_id,
                      refresh=False,
                      redirect_url_name='tournament_scores_refresh'):
    """Display scores of a tournament"""
    t = get_scores_visible_tournament_or_404(tournament_id, request.user)
    # No point refreshing if nothing can change
    if t.is_finished and (redirect_url_name == 'tournament_scores_refresh'):
        refresh = False
    tps = list(t.tournamentplayer_set.order_by('-score',
                                               'player__last_name',
                                               'player__first_name').select_related('player'))
    # Round number is start-time order, so preserve that explicitly.
    rds = list(t.round_set.order_by('start'))
    if t.show_current_scores:
        t_ranks_and_scores = None
    else:
        # Get the scores after the last finished Round, if any
        finished_round = next((rd for rd in reversed(rds) if rd.is_finished), None)
        if finished_round:
            t_ranks_and_scores = t.ranks_and_scores(after_round_num=rds.index(finished_round) + 1)
        else:
            # After Round 0, everyone had a score of zero
            t_ranks_and_scores = t.ranks_and_scores(after_round_num=0)

    round_player_map = {}
    if rds and tps:
        round_ids = [rd.id for rd in rds]
        player_ids = [tp.player_id for tp in tps]
        rps = RoundPlayer.objects.filter(the_round_id__in=round_ids,
                                         player_id__in=player_ids).select_related('player',
                                                                                  'the_round')
        round_player_map = {(rp.the_round_id, rp.player_id): rp for rp in rps}

    # Construct a list of dicts with {rank, tournament player, [round 1 player, ..., round n player]}
    scores = []
    for tp in tps:
        rs = []
        for r in rds:
            # This player didn't play this round if the key is missing
            rs.append(round_player_map.get((r.id, tp.player_id)))
        rank = tp.rank if t.show_current_scores else t_ranks_and_scores[tp.player][0]
        row = {'rank': f'{rank}',
               'player': tp,
               'rounds': rs}
        scores.append(row)
    # Sort rows by rank (they retain alphabetic order when tied)
    scores.sort(key=lambda row: float(row['rank']))
    # After sorting, replace UNRANKED with suitable text
    for row in scores:
        row['rank'] = row['rank'].replace(f'{Tournament.UNRANKED}', _('Unranked'))
    context = {'tournament': t, 'scores': scores, 'rounds': rds}
    if refresh:
        context['refresh'] = True
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse(redirect_url_name, args=(tournament_id,))
    # Display scores either with round scores or game scores, as appropriate
    if t.tournament_scoring_system_obj().uses_round_scores:
        template = 'tournaments/scores.html'
    else:
        template = 'tournaments/scores_no_round_scores.html'
    return render(request, template, context)


@require_safe
def team_scores(request,
                tournament_id,
                refresh=False,
                redirect_url_name='team_scores_refresh'):
    """Display team scores of a tournament"""
    t = get_scores_visible_tournament_or_404(tournament_id, request.user)
    # No point refreshing if nothing can change
    if t.is_finished and (redirect_url_name == 'team_scores_refresh'):
        refresh = False
    # If we're showing this as part of the tournament overview,
    # skip it if either there's no team round or the first team round
    # hasn't started
    show_page = True
    if refresh and redirect_url_name != 'team_scores_refresh':
        rds = t.team_rounds()
        # If any team round has finished, show the page
        show_page = rds.filter(is_finished=True).exists()
        # Otherwise, show it if a team round is in progress
        if not show_page:
            for r in rds:
                if r.in_progress():
                    show_page = True
                    break
    elif not t.team_size:
        raise Http404('Not a team tournament')
    if not show_page:
        # Redirect immediately
        return HttpResponseRedirect(reverse(redirect_url_name, args=(tournament_id,)))
    scores = []
    if t.show_current_scores:
        # Grab the team scores and ranks, all "if it ended now"
        team_scores = t.team_scores()
    else:
        # Get the scores after the last finished Round, if any
        r = t.round_set.filter(is_finished=True).last()
        if r:
            team_scores = t.team_scores(after_round_num=r.number())
        else:
            # After Round 0, all teams had a score of zero
            team_scores = t.team_scores(after_round_num=0)
    for team, (rank, score) in team_scores.items():
        row = {'rank': rank,
               'team': team,
               'score': score}
        scores.append(row)
    context = {'tournament': t, 'scores': scores}
    if refresh:
        context['refresh'] = True
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse(redirect_url_name, args=(tournament_id,))
    return render(request, 'tournaments/team_scores.html', context)


@require_safe
def graph(request, tournament_id):
    """Score graph for the specified tournament, as a PNG image"""
    t = get_scores_visible_tournament_or_404(tournament_id, request.user)
    with io.BytesIO() as f:
        # plot the scores
        fig = figure.Figure()
        ax = fig.subplots()
        rounds = t.round_set.all()
        # Get scores for each round in a suitable format
        all_scores = {}
        for tp in t.tournamentplayer_set.order_by('player'):
            all_scores[tp.player] = []
        max_score = 0.0
        for n, r in enumerate(rounds, start=1):
            if r.show_scores():
                for p, (rank, score) in t.ranks_and_scores(after_round_num=n).items():
                    all_scores[p].append((n, score))
                    if rank == 1:
                        max_score = score
        # This gives us 40 distinct colors
        ax.set_prop_cycle('color', plt.get_cmap('tab20b').colors + plt.get_cmap('tab20c').colors)
        # Add a line for each player
        for player in all_scores.keys():
            player_scores = all_scores[player]
            ax.plot([r for r, s in player_scores],
                    [s for r, s in player_scores],
                    label=str(player),
                    linewidth=2)
        ax.axis([1, n, 0.0, max_score])
        # Ticks at whole numbers of rounds
        ax.xaxis.set_major_locator(ticker.MultipleLocator(1))
        ax.set_xlabel(_('Round'))
        ax.set_ylabel(_('Score'))
        # Place the legend to the right of the graph
        ax.legend(bbox_to_anchor=(1.04, 1), borderaxespad=0)
        # Save it, auto-expanding the area to include the legend
        fig.savefig(f, format='png', bbox_inches="tight")
        graphic = f.getvalue()
    return HttpResponse(graphic, content_type="image/png")


@require_safe
def tournament_score_graph(request,
                           tournament_id,
                           refresh=False,
                           redirect_url_name='tournament_score_graph_refresh'):
    """Display the score graph for a tournament"""
    t = get_scores_visible_tournament_or_404(tournament_id, request.user)
    if t.is_finished and (redirect_url_name == 'tournament_score_graph_refresh'):
        # Don't bother refreshing if nothing can change
        refresh = False
    context = {'tournament': t}
    if refresh:
        context['refresh'] = True
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse(redirect_url_name,
                                          args=(tournament_id, ))
    return render(request, 'tournaments/score_graph.html', context)


@require_safe
def tournament_game_results(request,
                            tournament_id,
                            refresh=False,
                            redirect_url_name='tournament_game_results_refresh'):
    """Display the results of all the games of a tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    # No point refreshing if nothing can change
    if t.is_finished and (redirect_url_name == 'tournament_game_results_refresh'):
        refresh = False
    tps = list(t.tournamentplayer_set.order_by('player__last_name',
                                               'player__first_name').select_related('player'))
    rds = list(t.round_set.order_by('start'))
    rounds = list(range(1, len(rds) + 1))

    gp_map = {}
    if rds and tps:
        round_ids = [rd.id for rd in rds]
        player_ids = [tp.player_id for tp in tps]
        all_gps = GamePlayer.objects.filter(player_id__in=player_ids,
                                            game__the_round_id__in=round_ids).select_related(
                                                'game__the_round',
                                                'power',
                                                'player').order_by('game')
        for gp in all_gps:
            gp_map.setdefault((gp.player_id, gp.game.the_round_id), []).append(gp)

    # Construct a list of dicts with tournament player and a list of gameplayer sets, one per round
    results = []
    for tp in tps:
        # Create a list of GamePlayers, indexed by Round.
        rs = []
        for r in rds:
            rs.append(gp_map.get((tp.player_id, r.id), []))
        row = {'tournament_player': tp,
               'rounds': rs}
        results.append(row)
    context = {'tournament': t, 'results': results, 'rounds': rounds}
    if refresh:
        context['refresh'] = True
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse(redirect_url_name, args=(tournament_id,))
    return render(request, 'tournaments/game_results.html', context)


@require_safe
def tournament_best_countries(request,
                              tournament_id,
                              refresh=False,
                              redirect_url_name='tournament_best_countries_refresh'):
    """
    Display best countries of a tournament

    If the tournament is ongoing, this will be based one "if all games ended now".
    If the tournament is complete, it always puts any players with "best country"
    awards at the top.
    """
    t = get_scores_visible_tournament_or_404(tournament_id, request.user)
    # No point refreshing if nothing can change
    if t.is_finished and (redirect_url_name == 'tournament_best_countries_refresh'):
        refresh = False
    # gps is a dict, keyed by power, of lists of lists of gameplayers,
    # sorted by best country criterion
    if t.show_current_scores:
        gps = t.best_countries(whole_list=True)
    else:
        # get the best country list for the end of the last finished Round
        r = t.round_set.filter(is_finished=True).last()
        if r:
            gps = t.best_countries(whole_list=True, after_round_num=r.number())
        else:
            gps = t.best_countries(whole_list=True, after_round_num=0)
    # Move players with "best country" awards to the head of their respective list
    for p in GreatPower.objects.all():
        # Find the GamePlayers for the Players given this award at this Tournament
        for tournament_award in t.tournamentaward_set.filter(award__power=p).select_related('award'):
            gameplayers = []
            for ar in tournament_award.awardrecipient_set.select_related('tournament_player').order_by():
                tp = ar.tournament_player
                for rp in tp.roundplayers().all():
                    for gp in rp.gameplayers().filter(power=p):
                        gameplayers.append(gp)
                        for x in gps[p]:
                            try:
                                x.remove(gp)
                            except ValueError:
                                pass
            gps[p].insert(0, gameplayers)
        # Remove any now-empty lists
        try:
            gps[p].remove([])
        except ValueError:
            pass
    # We have to just pick a set here. Avalon Hill is most common in North America
    set_powers = GameSet.objects.get(name='Avalon Hill').setpower_set.order_by('power').select_related('power')
    # TODO Sort set_powers alphabetically by translated power.name
    # How many rows do we need?
    row_count = max((len(l) for l in (gps[power] for power in GreatPower.objects.all())))
    rows = []
    # Add a row at a time, containing the best remaining results for each power
    for i in range(row_count):
        row = []
        for p in set_powers:
            try:
                gp = gps[p.power].pop(0)
            except IndexError:
                gp = []
            row.append(gp)
        rows.append(row)
    context = {'tournament': t, 'powers': set_powers, 'rows': rows}
    if refresh:
        context['refresh'] = True
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse(redirect_url_name, args=(tournament_id,))
    return render(request, 'tournaments/best_countries.html', context)


@require_safe
def tournament_background(request, tournament_id, as_ticker=False):
    """Display background info for a tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    context = {'tournament': t, 'subject': 'Background', 'content': t.background()}
    if as_ticker:
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse('tournament_ticker',
                                          args=(tournament_id,))
        return render(request, 'tournaments/info_ticker.html', context)
    return render(request, 'tournaments/info.html', context)


@require_safe
def tournament_news(request, tournament_id, as_ticker=False):
    """Display the latest news of a tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    context = {'tournament': t, 'subject': 'News', 'content': news(t, include_scores=t.scores_visible_to(request.user))}
    if as_ticker:
        context['redirect_time'] = REFRESH_TIME
        context['redirect_url'] = reverse('tournament_ticker',
                                          args=(tournament_id,))
        return render(request, 'tournaments/info_ticker.html', context)
    return render(request, 'tournaments/info.html', context)


@require_safe
def tournament_round(request, tournament_id):
    """Display details of the currently in-progress round of a tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    r = t.current_round()
    if r:
        context = {'tournament': t, 'round': r}
        return render(request, 'rounds/detail.html', context)
    # TODO There must be a better way than this
    return HttpResponse("No round currently being played")


@permission_required('tournament.change_roundplayer')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_scores(request, tournament_id):
    """Provide a form to enter each player's score for each round"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    PlayerRoundScoreFormset = formset_factory(PlayerRoundScoreForm,
                                              extra=0,
                                              formset=BasePlayerRoundScoreFormset)
    data = []
    # Go through each player in the Tournament
    for tp in t.tournamentplayer_set.all():
        current = {'tp': tp, 'player': tp.player, 'overall_score': tp.score}
        for rp in tp.roundplayers():
            r = rp.the_round
            round_num = r.number()
            current[f'round_{round_num}'] = rp.score
            # Scores for any games in the round
            games = GamePlayer.objects.filter(player=tp.player,
                                              game__the_round=r).distinct()
            current[f'game_scores_{round_num}'] = ', '.join([str(g.score) for g in games])
        data.append(current)
    formset = PlayerRoundScoreFormset(request.POST or None,
                                      tournament=t,
                                      initial=data)
    if formset.is_valid():
        changed = False
        added_round_players = []
        changed_round_players = []
        changed_tournament_players = []
        for form in formset:
            if form.has_changed():
                changed = True
                tp = form.cleaned_data['tp']
                for r_name, value in form.cleaned_data.items():
                    # Skip if no score was entered
                    if not value:
                        continue
                    # We're only interested in the round score fields
                    if r_name.startswith('round_'):
                        # Extract the round number from the field name
                        i = int(r_name[6:])
                        # Find that Round
                        r = t.round_numbered(i)
                        # Update the score
                        rp, created = RoundPlayer.objects.update_or_create(
                            player=tp.player,
                            the_round=r,
                            defaults={'score': value})
                        if created:
                            added_round_players.append(rp)
                        else:
                            changed_round_players.append(rp)
                    elif r_name == 'overall_score':
                        # Store the player's tournament score
                        tp.score = value
                        tp.save(update_fields=['score'])
                        changed_tournament_players.append(tp)
        log_objects_action(request.user, added_round_players, ADDITION, [{'added': {}}],
                           form_name='PlayerRoundScoreForm')
        log_objects_change(request.user, changed_round_players, ['Score'],
                           form_name='PlayerRoundScoreForm')
        log_objects_change(request.user, changed_tournament_players, ['Score'],
                           form_name='PlayerRoundScoreForm')
        if changed:
            t.update_scores()
        # Redirect to the read-only version
        return HttpResponseRedirect(reverse('tournament_scores',
                                            args=(tournament_id,)))

    return render(request,
                  'tournaments/enter_scores.html',
                  {'tournament': t,
                   'formset': formset})


@permission_required('tournament.change_round')
@require_http_methods(['GET', 'HEAD', 'POST'])
def self_check_in_control(request, tournament_id):
    """Provide a form to control self-check-in for each round"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    round_set = t.round_set.all()
    enable_data = {}
    for num, r in enumerate(round_set.all(), 1):
        enable_data[f'round_{num}'] = r.enable_check_in
    form = EnableCheckInForm(request.POST or None,
                             tournament=t,
                             initial=enable_data)
    if form.is_valid():
        changed_rounds = []
        for r_name, value in form.cleaned_data.items():
            # Extract the round number from the field name
            i = int(r_name[6:])
            # Find that Round
            rd = t.round_numbered(i)
            fields = ['enable_check_in']
            if (value is True) and not rd.enable_check_in:
                # send emails if not already sent
                if not rd.check_in_email_sent:
                    failed, attempted = send_roll_call_emails(i, list(t.tournamentplayer_set.order_by()))
                    warn_about_failed_emails(request,
                                             (failed, attempted),
                                             ngettext_lazy('%(failed)d of %(attempted)d self-check-in email failed to send.',
                                                           '%(failed)d of %(attempted)d self-check-in emails failed to send.',
                                                           'attempted'))
                    # If they all failed, leave check_in_email_sent unset so they can be retried
                    if (attempted == 0) or (failed < attempted):
                        rd.check_in_email_sent = True
                        fields.append('check_in_email_sent')
            rd.enable_check_in = value
            rd.save(update_fields=fields)
            changed_rounds.append((rd, fields))
        for rd, fields in changed_rounds:
            log_objects_change(request.user, [rd], [field.replace('_', ' ').title() for field in fields],
                               form_name='EnableCheckInForm')
        # Redirect to the roll call page
        return HttpResponseRedirect(reverse('round_roll_call',
                                            args=(tournament_id, t.current_round().number())))

    return render(request,
                  'tournaments/self_check_in_control.html',
                  {'tournament': t,
                   'post_url': request.path_info,
                   'form': form})


@permission_required('tournament.add_preference')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_prefs(request, tournament_id):
    """Provide a form to enter player country preferences"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    if not t.powers_assigned_from_prefs():
        raise Http404('Tournament does not use power preferences')
    PrefsFormset = modelformset_factory(TournamentPlayer,
                                        form=PrefsForm,
                                        extra=0)
    queryset = t.tournamentplayer_set.select_related('player').order_by('player')
    formset = PrefsFormset(request.POST or None, queryset=queryset)
    if formset.is_valid():
        formset.save()
        log_formset_actions(request.user, formset)
        # If all went well, re-direct
        return HttpResponseRedirect(reverse('tournament_detail',
                                            args=(tournament_id,)))
    return render(request,
                  'tournaments/enter_prefs.html',
                  {'tournament': t,
                   'formset': formset})


@permission_required('tournament.add_preference')
# Any method other than GET is treated as an upload
@require_http_methods(['GET', 'POST'])
def upload_prefs(request, tournament_id):
    """Upload a CSV file to enter player country preferences"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    if not t.powers_assigned_from_prefs():
        raise Http404('Tournament does not use power preferences')
    if request.method == 'GET':
        return render(request,
                      'tournaments/upload_prefs.html',
                      {'tournament': t})
    try:
        csv_file = request.FILES['csv_file']
        if csv_file.multiple_chunks():
            messages.error(request,
                           f'Uploaded file is too big ({csv_file.size / (1024 * 1024):.2f} MB)')
            return HttpResponseRedirect(reverse('upload_prefs',
                                                args=(tournament_id,)))
        # TODO How do I know what charset to use?
        fp = StringIO(csv_file.read().decode('utf8'))
        reader = csv.DictReader(fp)
        for row in reader:
            try:
                tp = TournamentPlayer.objects.get(pk=row['Id'])
            except KeyError:
                messages.error(request, 'Failed to find player Id')
                return HttpResponseRedirect(reverse('upload_prefs',
                                                    args=(tournament_id,)))
            p = tp.player
            try:
                if p.first_name != row['First Name']:
                    messages.error(request, "Player first name doesn't match id")
                    return HttpResponseRedirect(reverse('upload_prefs',
                                                        args=(tournament_id,)))
            except KeyError:
                messages.error(request, 'Failed to find player First Name')
                return HttpResponseRedirect(reverse('upload_prefs',
                                                    args=(tournament_id,)))
            try:
                if p.last_name != row['Last Name']:
                    messages.error(request, "Player last name doesn't match id")
                    return HttpResponseRedirect(reverse('upload_prefs',
                                                        args=(tournament_id,)))
            except KeyError:
                messages.error(request, 'Failed to find player Last Name')
                return HttpResponseRedirect(reverse('upload_prefs',
                                                    args=(tournament_id,)))
            # Player data matches, so go ahead and parse the preferences
            try:
                ps = row['Preferences']
            except KeyError:
                messages.error(request, 'Failed to find player Preferences')
                return HttpResponseRedirect(reverse('upload_prefs',
                                                    args=(tournament_id,)))
            try:
                tp.create_preferences_from_string(ps)
                log_objects_change(request.user, [tp], ['Preferences'],
                                   form_name='Preferences CSV import')
            except InvalidPreferenceList:
                messages.error(request, f'Invalid preference string {ps}')
                return HttpResponseRedirect(reverse('upload_prefs',
                                                    args=(tournament_id,)))
    except Exception as e:
        messages.error(request, 'Unable to upload file: ' + repr(e))

    return HttpResponseRedirect(reverse('enter_prefs',
                                        args=(tournament_id,)))


@require_safe
def prefs_csv(request, tournament_id):
    """Download a template CSV file to enter player country preferences"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    # Want the default player order
    tps = t.tournamentplayer_set.all()
    # What fields we want to write
    headers = ['Id',
               'First Name',
               'Last Name',
               'Preferences',
              ]

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{t.name}_{t.start_date.year}_prefs.csv"'

    writer = csv.DictWriter(response, fieldnames=headers)
    writer.writeheader()
    # One row per player (row order and field order don't matter)
    for tp in tps:
        p = tp.player
        row_dict = {'Id': tp.id,
                    'First Name': p.first_name,
                    'Last Name': p.last_name,
                    'Preferences': tp.prefs_string(),
                   }
        # Write this player's row out
        writer.writerow(row_dict)

    return response


def _previous_bias(tournament, user):
    """
    Find bias in other visible Tournaments for players in this one.

    Returns a set of SeederBias objects
    """
    players = [tp.player for tp in tournament.tournamentplayer_set.order_by()]
    # Start with all SeederBiases except any from this tournament
    sb_set = SeederBias.objects.exclude(player1__tournament=tournament)
    # Look for any where both players are in this tournament
    sb_set = sb_set.filter(player1__player__in=players,
                           player2__player__in=players)
    # Remove any from tournaments the user can't see
    sb_list = [sb for sb in sb_set if sb.player1.tournament.can_be_viewed_by(user)]
    # TODO remove any where the current tournament already has a bias for those
    #      players?
    # Note that this list will include SeederBiases in published tournaments
    # that the current user isn't a manager for, which they can't otherwise see.
    # We could restrict it to just tournaments that they manage, but it's more
    # useful to be more inclusive, and I don't think the knowledge leak should matter
    return sb_list


@permission_required('tournament.add_seederbias')
@require_http_methods(['GET', 'HEAD', 'POST'])
def seeder_bias(request, tournament_id):
    """Display or add SeederBias objects for the Tournament"""
    user = request.user
    t = get_visible_tournament_or_404(tournament_id, user)
    # Only display the page if the user can manage the tournament
    # (but still display it if the tournament is no longer editable)
    if not t.can_be_managed_by(user):
        raise Http404('User is not a manager of the tournament, or superuser')
    sb_set = SeederBias.objects.filter(player1__tournament=t)
    form = SeederBiasForm(request.POST or None,
                          tournament=t)
    if request.method == 'POST':
        if t.is_finished or not t.editable:
            raise Http404('Tournament is finished or not editable')
        for k in request.POST.keys():
            if k.startswith('delete_'):
                # Extract the SeederBias pk from the button name
                pk = int(k[7:])
                SeederBias.objects.filter(pk=pk).delete()
                # Redirect back here to flush the POST data
                return HttpResponseRedirect(reverse('seeder_bias',
                                                    args=(tournament_id,)))
        if form.is_valid():
            seeder_bias = form.save()
            log_form_action(request.user, form, seeder_bias, ADDITION, add=True)
            # Redirect back here to flush the POST data
            return HttpResponseRedirect(reverse('seeder_bias',
                                                args=(tournament_id,)))
    context = {'tournament': t,
               'biases': sb_set,
               'form': form,
               'previous_biases': _previous_bias(t, user)}
    return render(request, 'tournaments/seeder_bias.html', context)


@permission_required('tournament.change_tournamentplayer')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_awards(request, tournament_id):
    """Enter awards for the Tournament"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    tournament_awards = list(t.tournamentaward_set.select_related('award').order_by('award__name'))
    formsets = [AwardRecipientFormSet(request.POST or None,
                                      instance=tournament_award,
                                      prefix=f'ta-{tournament_award.pk}')
               for tournament_award in tournament_awards]
    if request.method == 'POST' and all(fs.is_valid() for fs in formsets):
        with transaction.atomic():
            for fs in formsets:
                fs.save()
                log_formset_actions(request.user, fs)
        # Redirect to the read-only version
        return HttpResponseRedirect(reverse('tournament_awards',
                                            args=(tournament_id,)))
    context = {'tournament': t,
               'award_formsets': list(zip(tournament_awards, formsets))}
    return render(request, 'tournaments/awards_form.html', context)


@permission_required('tournament.change_tournamentplayer')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_handicaps(request, tournament_id):
    """Enter handicaps for the Tournament"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    # Only valid for Tournaments with handicaps
    if not t.handicaps:
        raise Http404('Tournament does not use handicaps')
    HandicapsFormset = modelformset_factory(TournamentPlayer,
                                            form=HandicapForm,
                                            extra=0)
    queryset = t.tournamentplayer_set.select_related('player').order_by('player')
    formset = HandicapsFormset(request.POST or None, queryset=queryset)
    if formset.is_valid():
        formset.save()
        log_formset_actions(request.user, formset)
        t.update_scores()
        # Redirect to the TP index page
        return HttpResponseRedirect(reverse('tournament_players',
                                            args=(tournament_id,)))
    return render(request,
                  'tournaments/enter_handicaps.html',
                  {'tournament': t,
                   'formset': formset})


@permission_required('tournament.change_tournamentplayer')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_player_ranks(request, tournament_id):
    """Provide a form to set official TournamentPlayer rank overrides."""
    tournament = get_modifiable_tournament_or_404(tournament_id, request.user)
    RankFormset = modelformset_factory(TournamentPlayer,
                                       form=TournamentPlayerRankOverrideForm,
                                       extra=0)
    queryset = tournament.tournamentplayer_set.select_related('player').order_by('calculated_rank', 'player')
    formset = RankFormset(request.POST or None, queryset=queryset)
    if formset.is_valid():
        formset.save()
        log_formset_actions(request.user, formset)
        return HttpResponseRedirect(reverse('tournament_scores', args=(tournament_id,)))
    return render(request,
                  'tournaments/enter_ranks.html',
                  {'tournament': tournament,
                   'formset': formset,
                   'entity_name': _('Player'),
                   'empty_message': _('No players are registered for this tournament.'),
                   'post_url': request.path_info})


@permission_required('tournament.change_team')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_team_ranks(request, tournament_id):
    """Provide a form to set official Team rank overrides."""
    tournament = get_modifiable_tournament_or_404(tournament_id, request.user)
    if not tournament.team_size:
        raise Http404('Tournament does not use teams')
    RankFormset = modelformset_factory(Team,
                                       form=TeamRankOverrideForm,
                                       extra=0)
    queryset = tournament.team_set.order_by('calculated_rank', 'name')
    formset = RankFormset(request.POST or None, queryset=queryset)
    if formset.is_valid():
        formset.save()
        log_formset_actions(request.user, formset)
        return HttpResponseRedirect(reverse('team_scores', args=(tournament_id,)))
    return render(request,
                  'tournaments/enter_ranks.html',
                  {'tournament': tournament,
                   'formset': formset,
                   'entity_name': _('Team'),
                   'empty_message': _('There are no teams in this tournament.'),
                   'post_url': request.path_info})


@require_safe
def teams(request, tournament_id):
    """Show the registered teams"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    if not t.team_size:
        raise Http404('Tournament does not use teams')
    context = {'tournament': t}
    return render(request, 'tournaments/teams.html', context)


@permission_required('tournament.add_team')
@require_http_methods(['GET', 'HEAD', 'POST'])
def enter_teams(request, tournament_id):
    """Form to create or edit teams"""
    t = get_modifiable_tournament_or_404(tournament_id, request.user)
    # Only valid for Tournaments with teams
    if not t.team_size:
        raise Http404('Tournament does not use teams')
    # Calculate a sensible number of teams
    expected_teams = t.tournamentplayer_set.count() // t.team_size
    TeamsFormset = modelformset_factory(Team,
                                        form=TeamForm,
                                        extra=max(1, expected_teams - t.team_set.count()),
                                        formset=BaseTeamsFormset)
    formset = TeamsFormset(request.POST or None,
                           tournament=t,
                           queryset=t.team_set.all())
    if formset.is_valid():
        added_teams = []
        changed_teams = []
        changed_team_fields = set()
        try:
            with transaction.atomic():
                for form in formset:
                    if form.has_changed():
                        tm = form.instance
                        team_created = not tm.pk
                        old_players = set(tm.players.values_list('pk', flat=True)) if tm.pk else set()
                        if tm.pk:
                            tm.name = form.cleaned_data['name']
                        else:
                            tm = Team(tournament=t,
                                      name=form.cleaned_data['name'])
                        # Validate basic model fields/constraints before write.
                        tm.full_clean()
                        tm.save()
                        # Put together a list of players that should be on the team
                        players = []
                        for r_name, value in form.cleaned_data.items():
                            if r_name.startswith('player_') and value is not None:
                                players.append(value)
                        # Update membership and enforce model-level validation.
                        tm.players.set(players)
                        tm.full_clean()
                        if team_created:
                            added_teams.append(tm)
                        else:
                            changed_teams.append(tm)
                            if 'name' in form.changed_data:
                                changed_team_fields.add('Name')
                            if old_players != {player.pk for player in players}:
                                changed_team_fields.add('Players')
        except (IntegrityError, ValidationError) as exc:
            if isinstance(exc, IntegrityError):
                form.add_error(None, _('Team could not be saved due to a database constraint.'))
                return render(request,
                              'tournaments/enter_teams.html',
                              {'tournament': t,
                               'formset': formset})
            if hasattr(exc, 'error_dict'):
                player_field_map = {
                    value.pk: field_name
                    for field_name, value in form.cleaned_data.items()
                    if field_name.startswith('player_') and value is not None
                }
                for field_name, errors in exc.error_dict.items():
                    for err in errors:
                        target_field = field_name if field_name in form.fields else None
                        if field_name == 'players':
                            player_id = (err.params or {}).get('player_id')
                            if player_id in player_field_map:
                                target_field = player_field_map[player_id]
                        form.add_error(target_field, err)
            else:
                for err in exc.messages:
                    form.add_error(None, err)
            return render(request,
                          'tournaments/enter_teams.html',
                          {'tournament': t,
                           'formset': formset})
        log_objects_action(request.user, added_teams, ADDITION, [{'added': {}}],
                           form_name='TeamForm')
        log_objects_change(request.user, changed_teams,
                           sorted(changed_team_fields),
                           form_name='TeamForm')
        # Redirect to the teams page
        return HttpResponseRedirect(reverse('teams',
                                            args=(tournament_id,)))
    return render(request,
                  'tournaments/enter_teams.html',
                  {'tournament': t,
                   'formset': formset})


@require_safe
def api(request, tournament_id, version):
    """JSON API to retrieve data"""
    if version != 1:
        raise Http404(f'Invalid API version {version}')
    t = get_visible_tournament_or_404(tournament_id, request.user)
    show_scores = t.scores_visible_to(request.user)
    rds = t.round_set.all()
    rounds = {}
    for num, r in enumerate(rds, 1):
        games = {}
        for g in r.game_set.all():
            # Include any passed DrawProposal
            dp = g.passed_draw()
            if dp:
                draw = {'season': dp.get_season_display(),
                        'year': dp.year,
                        'powers': []}
                for p in dp.drawing_powers.all():
                    draw['powers'].append(str(p))
            else:
                draw = None
            players = {}
            gps = {gp.power_id: gp for gp in g.gameplayer_set.filter(power__isnull=False).select_related('player')}
            ccs = g.centrecount_set.order_by('year')
            for power in GreatPower.objects.all():
                entry = {}
                gp = gps.get(power.id)
                if gp:
                    entry = {'name': str(gp.player),
                             'id': gp.player.pk,
                             'wdr_id': gp.player.wdr_player_id,
                             'location': gp.player.location}
                    score_is_final = gp.score_is_final()
                    if score_is_final and show_scores:
                        entry['score'] = gp.score
                else:
                    score_is_final = g.is_finished
                final_cc = ccs.filter(power=power).last()
                if score_is_final and final_cc:
                    entry['final_scs'] = final_cc.count
                elim_cc = ccs.filter(power=power, count=0).first()
                entry['elimination_year'] = elim_cc.year if elim_cc else None
                if dp:
                    entry['in_draw'] = power in dp.drawing_powers.all()
                players[str(power)] = entry
            games[g.name] = {'sandbox': g.external_url,
                             'started': g.started_at,
                             'players': players,
                             'draw': draw}
        rounds[num] = {'games': games}
        if show_scores:
            rounds[num]['scoring_system'] = r.scoring_system
    results = []
    tournament_players = t.tournamentplayer_set.select_related('player').order_by()
    for tp in tournament_players:
        player = tp.player
        entry = {'player_name': str(player),
                 'player_wdr_id': player.wdr_player_id,
                 'player_id': player.pk,
                 'first_name': player.first_name,
                 'last_name': player.last_name,
                 'nationalities': [country.code for country in player.nationalities],
                 'backstabbr_username': tp.backstabbr_username,
                 'backstabbr_profile_url': player.backstabbr_profile_url,
                 'player_url': request.build_absolute_uri(player.get_absolute_url()),
                 'player_wdr_id': player.wdr_player_id,
                 'player_wdr_url': player.wdr_url(),
                 'location': tp.location,
                 'awards': []}
        results.append(entry)
        for award in tp.awards.all():
            award_entry = {'name': award.name,
                           'power': str(award.power)}
            entry['awards'].append(award_entry)
        if not show_scores:
            continue
        entry['ranking'] = None if tp.rank == Tournament.UNRANKED else tp.rank
        entry['score'] = tp.score
        entry['score_breakdown'] = []
        rps = player.roundplayer_set.order_by('player')
        for num, r in enumerate(rds, 1):
            try:
                rp = rps.get(the_round=r)
            except RoundPlayer.DoesNotExist:
                # Skip rounds they didn't show up for
                continue
            if t.tournament_scoring_system_obj().uses_round_scores:
                entry['score_breakdown'].append({'round': num,
                                                 'score': rp.score,
                                                 'dropped': rp.score_dropped})
            else:
                for gp in rp.gameplayers():
                    entry['score_breakdown'].append({'round': num,
                                                     'game': gp.game.name,
                                                     'score': gp.score,
                                                     'dropped': gp.score_dropped})
    managers = []
    for u in t.managers.all():
        try:
            player = u.player
        except User.player.RelatedObjectDoesNotExist:
            print(f"User {u} does not have an associated Player")
        else:
            entry = {'name': str(player),
                     'id': player.pk,
                     'wdr_id': player.wdr_player_id}
            managers.append(entry)
    data = {'name': t.name,
            'year': t.start_date.year,
            'url': request.build_absolute_uri(t.get_absolute_url()),
            'format': t.get_format_display(),
            'wdr_id': t.wdr_tournament_id,
            'wdd_id': t.wdd_tournament_id,
            'start_date': t.start_date,
            'end_date': t.end_date,
            'location': t.location,
            'dbn_coverage': [d.dbn_url for d in t.dbncoverage_set.all()],
            'managers': managers,
            'rounds': rounds,
            'results': results}
    if show_scores:
        data['tournament_scoring_system'] = t.tournament_scoring_system
        data['round_scoring_system'] = t.round_scoring_system
    return JsonResponse(data)


@require_safe
def round_index(request, tournament_id):
    """Display a list of rounds of a tournament"""
    t = get_visible_tournament_or_404(tournament_id, request.user)
    the_list = t.round_set.all()
    context = {'tournament': t, 'round_list': the_list}
    return render(request, 'rounds/index.html', context)
