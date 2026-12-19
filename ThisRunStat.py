import json
import os
import time
import requests
from bs4 import BeautifulSoup
import re
from urllib.parse import urlparse


class PageNotFound(Exception):
    pass


class ResultsNotLoaded(Exception):
    pass


class DictOfList(dict):
    def add(self, key, value):
        if key in self:
            self[key].append(value)
        else:
            self[key] = [value]


class Participant:
    def __init__(self, name, runs, vols, rewards: set, roles: list, club=None, runner=False):
        self.name = name
        self.runner = runner
        self.roles = roles
        self.runs = runs
        self.vols = vols
        self.rewards = rewards
        self.club = club

    def __gt__(self, other):
        return self.name > other.name


class Start:

    def __init__(self):
        self.participants_ = dict()
        self.unknown_runners = 0
        self.unknown_volunteers = 0
        self.team = str()

    def add_participant(self, participant_id, participant: Participant):
        if participant_id not in self.participants_.keys():
            self.participants_[participant_id] = participant
        else:
            self.update_participant(participant_id, participant)

    def update_participant(self, participant_id, participant: Participant):
        if participant_id not in self.participants_.keys():
            raise AttributeError("Участник с таким id ещё не создан")

        if (self.participants_[participant_id].name != participant.name or
                self.participants_[participant_id].runs != participant.runs or
                self.participants_[participant_id].vols != participant.vols or
                self.participants_[participant_id].club != participant.club):
            raise AttributeError("Произошло нечто ужасное. Похоже, что программа всё напутала...")

        if participant.roles:
            self.participants_[participant_id].roles.append(participant.roles[0])

        if participant.runner:
            self.participants_[participant_id].runner = participant.runner

        self.participants_[participant_id].rewards.update(participant.rewards)


    def get_round_clubs_runs_and_vols(self):
        round_and_club_run_dict = DictOfList()
        round_and_club_vol_dict = DictOfList()
        for participant in self.participants_.values():
            # 10 и 25 — частные случаи кратности 5, поэтому достаточно проверки % 5.
            # Проверки независимые: участник может быть юбиляром и как бегун, и как волонтёр.
            if participant.runner and participant.runs != 0 and participant.runs % 5 == 0:
                round_and_club_run_dict.add(participant.runs, participant)

            if participant.roles and participant.vols != 0 and participant.vols % 5 == 0:
                round_and_club_vol_dict.add(participant.vols, participant)

        return round_and_club_run_dict, round_and_club_vol_dict

    def get_rewards(self):
        rewards_dict = dict()
        for participant in self.participants_.values():
            if participant.rewards:
                # У разных людей может быть одинаковое имя, поэтому объединяем награды,
                # а не перезаписываем записи.
                rewards_dict.setdefault(participant.name, set()).update(participant.rewards)
        return rewards_dict

    def get_participants_number(self):
        return len(self.participants_) + self.get_unknown_participants_number()

    def get_unknown_participants_number(self):
        return self.unknown_runners + self.unknown_volunteers

    def get_unknown_runners_number(self):
        return self.unknown_runners

    def get_unknown_volunteers_number(self):
        return self.unknown_volunteers

    def get_team_text(self):
        return self.team

    def get_runners_number(self):
        return sum(1 for participant in self.participants_.values()
                   if participant.runner) + self.unknown_runners

    def get_volunteers_number(self):
        return sum(1 for participant in self.participants_.values()
                   if participant.roles) + self.unknown_volunteers

    def get_clubs_set(self):
        clubs = set()
        for participant in self.participants_.values():
            if participant.club and participant.club != 'None':
                clubs.add(participant.club)

        if clubs:
            clubs = sorted(clubs,
                           key=lambda x: (not any('\u0400' <= c <= '\u04FF' for c in x), x.lower()))

        return clubs

class ProcessorOfStart:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/58.0.3029.110 Safari/537.36 "
    }

    def __init__(self, url):
        self.url = url.strip() if isinstance(url, str) else url
        self.response = self.__get_url_response(self.url)
        self.start = Start()

    def process_start(self):
        soup = BeautifulSoup(self.response.text, 'html.parser')
        runners_table, volunteer_table = self.__get_tables(soup)
        has_rows = any(
            table is not None and table.find('tr') is not None
            for table in (runners_table, volunteer_table)
        )
        if not has_rows:
            raise ResultsNotLoaded("Результаты старта не загружены")
        self.__process_runnres_table(runners_table)
        self.__process_volunteer_table(volunteer_table)
        self.__get_vol_team_text(soup)
        return self.start

    def __get_url_response(self, url):
        response = requests.get(url, headers=self.headers, timeout=30)
        if response.status_code == 200:
            return response
        else:
            raise PageNotFound("URL недоступен")

    def __process_runnres_table(self, runners_table):
        if runners_table is None:
            return
        for row in runners_table.find_all("tr"):
            try:
                user_id = self.__userlink_to_userid(row.find("a")['href'])
            except (AttributeError, TypeError, ValueError):
                self.start.unknown_runners += 1
                continue

            try:
                name = row.find("a").string
                runs, vols = self.__parese_userstat(row.find('div', 'user-stat').find_all('span'))
                rewards = self.__parse_rewards(row.find('div', {'class': 'table-achievments'}))
                runner = True
                club = self.__parse_club(row)
                self.start.add_participant(user_id, Participant(name=name,
                                                                runs=runs,
                                                                vols=vols,
                                                                rewards=rewards,
                                                                roles=[],
                                                                club=club,
                                                                runner=runner))
            except (AttributeError, TypeError, ValueError, IndexError) as e:
                print(f"Пропущена строка бегуна: {e}")

    def __process_volunteer_table(self, volunteer_table):
        if volunteer_table is None:
            return
        for row in volunteer_table.find_all("tr"):
            try:
                user_id = self.__userlink_to_userid(row.find("a")['href'])
            except (AttributeError, TypeError, ValueError):
                self.start.unknown_volunteers += 1
                continue

            try:
                name = row.find("a").string
                runs, vols = self.__parese_userstat(row.find('div', 'user-stat').find_all('span'))
                rewards = self.__parse_rewards(row.find('div', {'class': 'volunteer__role'}))
                role = [row.find('div', {'class': 'volunteer__role'}).find('span', title=None).text]
                club = self.__parse_club(row)
                self.start.add_participant(user_id, Participant(name=name,
                                                                runs=runs,
                                                                vols=vols,
                                                                rewards=rewards,
                                                                club=club,
                                                                roles=role))
            except (AttributeError, TypeError, ValueError, IndexError) as e:
                print(f"Пропущена строка волонтёра: {e}")
        return

    def __get_vol_team_text(self, soup):
        team_div = soup.find('div', {'class': 'volunteer-list'})
        if team_div is None:
            self.start.team = ''
            return
        ans = team_div.text.strip().replace('\n', ' ')
        self.start.team = re.sub(' +', ' ', ans)

    @staticmethod
    def __get_tables(soup):
        runners_table_el = soup.find("table", {'id': 'results-table_runner'})
        runners_table = runners_table_el.tbody if runners_table_el is not None else None

        volunteer_table = None
        volunteer_header = soup.find(
            'th', string=lambda value: value is not None and value.strip() == 'Волонтёр'
        )
        if volunteer_header is not None:
            volunteer_table_el = volunteer_header.find_parent('table')
            if volunteer_table_el is not None:
                volunteer_table = volunteer_table_el.tbody

        return runners_table, volunteer_table

    @staticmethod
    def __userlink_to_userid(link: str):
        path = urlparse(link).path.rstrip('/')
        user_id = path.split('/')[-1]
        try:
            int(user_id)
        except ValueError:
            raise AttributeError
        return user_id

    @staticmethod
    def __parese_userstat(userstat):
        run_stat = 0
        vol_stat = 0

        for stat in userstat:
            if 'финиш' in stat.string:
                run_stat = int(stat.string.split()[0])
            elif 'волонт' in stat.string:
                vol_stat = int(stat.string.split()[0])
            else:
                raise ValueError("Ошибка в парсинге статистики пользователя: неожиданный символ")
        return run_stat, vol_stat

    @staticmethod
    def __parse_rewards(rewards_html):
        rewards = set()
        for span in rewards_html.find_all('span', title=True):
            rewards.add(span.attrs['title'])

        return rewards

    @staticmethod
    def __parse_club(row):
        for link in row.find_all('a', href=True):
            if '/clubs/' in link['href']:
                club_name = link.get_text(strip=True)
                if club_name:
                    return club_name
                return None

        return None


def is_valid_result_url(url):
    if not isinstance(url, str):
        return False

    try:
        parsed = urlparse(url.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False

    if parsed.scheme != 'https' or hostname != '5verst.ru':
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if port not in (None, 443):
        return False

    parts = parsed.path.rstrip('/').split('/')
    if len(parts) != 4 or parts[0] != '' or parts[2] != 'results':
        return False

    location, result_id = parts[1], parts[3]
    if not location:
        return False

    return result_id == 'latest' or re.fullmatch(r'\d{2}\.\d{2}\.\d{4}', result_id) is not None

def print_run_clubs(run_clubs: set):
    ans = ""
    if run_clubs:
        for club in run_clubs:
            ans += str(club) + ', '

        ans = ans[:-2]
        ans += '\n\n'

    return ans

def print_round_clubs(round_clubs):
    ans = ""
    for round_number in sorted(round_clubs.keys()):
        participant: Participant
        for participant in sorted(round_clubs[round_number]):
            ans += str(round_number) + ': ' + participant.name + '\n'
    return ans


def print_name_to_rewards(rewards: dict):
    ans = ""
    for name in rewards:
        ans += name + ':\n'
        for reward in sorted(rewards[name]):
            ans += reward + '\n'

    return ans


def print_reward_to_names(name_to_rewards: dict):
    all_rewards = set()
    reward_to_names = dict()
    ans = ""
    for rewards_set in name_to_rewards.values():
        all_rewards.update(rewards_set)
    for reward in all_rewards:
        reward_to_names[reward] = set()
        for name in name_to_rewards:
            if reward in name_to_rewards[name]:
                reward_to_names[reward].add(name)

    for reward in reward_to_names:
        reward_cleared = str(reward).replace('!','',1)
        ans += '\n' + reward_cleared + ':\n'
        for name in sorted(reward_to_names[reward]):
            ans += name + '\n'

    return ans


if __name__ == '__main__':
    DEBUG = True

    if DEBUG:
        link = 'https://5verst.ru/gorkypark/results/16.09.2023//'
        link_valid = is_valid_result_url(link)
    else:
        link = input('Скопируйте ссылку: \n')
        link_valid = is_valid_result_url(link)

    if link_valid:
        try:
            PS = ProcessorOfStart(link)
        except PageNotFound:
            print('Страница не найдена. Перезапустите программу, проверьте ссылку и попробуйте ещё раз')
            input()
            raise PageNotFound

        start = PS.process_start()
        [round_runs, round_vols] = start.get_round_clubs_runs_and_vols()
        answer = str()
        answer += (
            'Всего участников: ' + str(start.get_participants_number()) +
            ' (из них неизвестных: ' + str(start.get_unknown_participants_number()) + ')\n'
        )
        answer += (
            'Всего бегунов: ' + str(start.get_runners_number()) +
            ' (из них неизвестных: ' + str(start.get_unknown_runners_number()) + ')\n'
        )
        answer += (
            'Всего волонтёров: ' + str(start.get_volunteers_number()) +
            ' (из них неизвестных: ' + str(start.get_unknown_volunteers_number()) + ')\n'
        )
        answer += 'Всего неизвестных: ' + str(start.get_unknown_participants_number()) + '\n' + '\n'
        answer += start.get_team_text() + '\n' + '\n'
        answer += 'Беговые клубы на сегодняшнем старте: \n' + print_run_clubs(start.get_clubs_set())
        answer += "Юбилейные волонтёрства: \n" + print_round_clubs(round_vols) + '\n' + '\n'
        answer += "Юбилейные финиши: \n" + print_round_clubs(round_runs) + '\n' + '\n'
        rewards = start.get_rewards()
        answer += "Награды: \n" + print_reward_to_names(rewards) + '\n' + '\n'
        print(answer)
    else:
        print('Неправильная ссылка! Перезапустите программу, проверьте ссылку и попробуйте ещё раз')
        input()
