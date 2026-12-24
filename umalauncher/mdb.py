import os
from pathlib import Path
import sqlite3
import threading
import traceback

from loguru import logger
import constants
import gui
import util

DB_PATH = None
_MDB_CACHE_LOCK = threading.RLock()
_MDB_CACHE_FINGERPRINT = None

# _SKILL_CATALOG tuple indexes.
_SKILL_GROUP_ID = 0
_SKILL_RARITY = 1
_SKILL_GROUP_RATE = 2
_SKILL_CATEGORY = 3

_QUERY_CATALOG_FINGERPRINT = None
_SKILL_CATALOG = {}
_SKILLS_BY_GROUP = {}
_SKILLS_BY_GROUP_RARITY = {}
_CARD_INHERENT_SKILLS = {}
_SUPPORT_HINT_POOL_DICT = {}

RACE_PROGRAM_NAME_DICT = {}
SKILL_COSTS_DICT = {}
STATUS_NAME_DICT = {}
OUTFIT_NAME_DICT = {}
SUPPORT_CARD_DICT = {}
CHARA_NAME_DICT = {}
SKILL_NAME_DICT = {}
SUPPORT_NAME_DICT = {}
RACE_NAME_DICT = {}
RACE_DISTANCE_DICT = {}
RACE_SURFACE_DICT = {}
GROUP_CARD_EFFECT_IDS = []
PROGRAM_ID_DICT = {}
SKILL_ID_DICT = {}
SINGLE_MODE_UNIQUE_CHARA_DICT = {}

# Lazy scenario/deck caches invalidated on update_mdb_cache().
_UAF_REQUIRED_RANK_CACHE = None
_UAF_TRAINING_EFFECTS_CACHE = None
_COOKING_SUCCESS_ODDS_CACHE = None
_COOKING_POWER_DATA_CACHE = None
_COOKING_VEG_MAX_CACHE = None
_SUPPORT_CARD_RACE_BONUS_CACHE = None
_EVENT_TITLES_CACHE = {}

_RACE_BONUS_LIMIT_LEVELS = (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50)
_SUPPORT_BASE_LEVELS = {1: 20, 2: 25, 3: 30}


def get_db_path():
    global DB_PATH
    with _MDB_CACHE_LOCK:
        if DB_PATH:
            return DB_PATH

    candidate = os.path.expandvars("%userprofile%\\AppData\\LocalLow\\Cygames\\Umamusume\\master\\master.mdb")
    # New installs have the files in the game directory
    if not os.path.exists(candidate):
        logger.debug(f"Could not find mdb at path: {candidate}, trying game install directory")
        game_install_path = util.get_game_folder()
        if game_install_path is None:
            logger.error("Could not find game install path")
            util.show_error_box_no_report(
                "Error",
                f"Could not find the game database file at path: {candidate}, and could not find game install directory. Ensure you have the game installed. <br>Uma Launcher will now close.",
            )
            if gui.THREADER:
                gui.THREADER.stop()
            return candidate
        candidate = os.path.join(game_install_path, "UmamusumePrettyDerby_Data\\Persistent\\master\\master.mdb")
        if not os.path.exists(candidate):
            logger.error(f"Could not find mdb at game install path: {candidate}")
            util.show_error_box_no_report(
                "Error",
                "Could not find the game database file.<br>Make sure the game is installed. If the game is updating, try restarting Uma Launcher after the update finishes.<br>Uma Launcher will now close.",
            )
            if gui.THREADER:
                gui.THREADER.stop()
            return candidate

    with _MDB_CACHE_LOCK:
        if not DB_PATH:
            DB_PATH = candidate
            logger.debug(f"Using mdb path: {DB_PATH}")
        return DB_PATH


def _get_db_fingerprint():
    """Return the stable identity used to invalidate master-data caches."""
    db_path = os.path.realpath(os.path.abspath(get_db_path()))
    stat = os.stat(db_path)
    return os.path.normcase(db_path), stat.st_mtime_ns, stat.st_size


class Connection:
    def __init__(self):
        self.conn = None
        try:
            db_path = get_db_path()
            if db_path is None:
                raise sqlite3.OperationalError("Database path could not be determined.")
            db_uri = Path(os.path.abspath(db_path)).as_uri()
            self.conn = sqlite3.connect(f"{db_uri}?mode=ro", uri=True)
        except sqlite3.OperationalError:
            util.show_error_box_no_report(
                "Connection Error",
                "Could not connect to the game database.<br>Try restarting Uma Launcher after the game updates.<br>Uma Launcher will now close.",
            )
            if gui.THREADER:
                gui.THREADER.stop()
            raise

    def __enter__(self):
        return self.conn, self.conn.cursor()

    def __exit__(self, exc_type, exc_value, exc_tb):
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None
        if exc_type is not None:
            logger.error(f"Database context error: {exc_type.__name__}: {exc_value}")
        return False


def get_columns(cursor):
    return [desc[0] for desc in cursor.description]


def rows_to_dict(rows, columns, keep_newline=False):
    return [
        {
            columns[i]: data if not isinstance(data, str) or keep_newline else data.replace("\\n", "")
            for i, data in enumerate(row)
        }
        for row in rows
    ]


def _query_text_category(cursor, category):
    cursor.execute('SELECT "index", text FROM text_data WHERE category = ?', (category,))
    return dict(cursor.fetchall())


def _query_race_program_name_dict(cursor):
    cursor.execute(
        """SELECT s.id, t.text
        FROM single_mode_program s
        INNER JOIN text_data t ON s.race_instance_id = t."index" AND t.category = 28"""
    )
    return dict(cursor.fetchall())


def _query_skill_costs_dict(cursor):
    cursor.execute("SELECT id, need_skill_point FROM single_mode_skill_need_point")
    return {str(skill_id): cost for skill_id, cost in cursor.fetchall()}


def _query_support_card_dict(cursor):
    cursor.execute("SELECT id, rarity, command_id, support_card_type, chara_id FROM support_card_data")
    return {row[0]: row[1:] for row in cursor.fetchall()}


def _query_race_course_dicts(cursor):
    cursor.execute(
        """SELECT smp.id, rcs.distance, rcs.ground
        FROM single_mode_program smp
        JOIN race_instance ri ON smp.race_instance_id = ri.id
        JOIN race r ON ri.race_id = r.id
        JOIN race_course_set rcs ON r.course_set = rcs.id"""
    )
    distance_dict = {}
    surface_dict = {}
    for program_id, distance, ground in cursor.fetchall():
        distance_dict[program_id] = distance
        surface_dict[program_id] = ground
    return distance_dict, surface_dict


def _query_group_card_effect_ids(cursor):
    try:
        cursor.execute("SELECT id, effect_id FROM support_card_data WHERE support_card_type = 3")
        return cursor.fetchall()
    except sqlite3.OperationalError as e:
        logger.error(f"get_group_card_effect_ids failed: {e}\n{traceback.format_exc()}")
        return []


def _query_program_id_dict(cursor):
    try:
        cursor.execute(
            """
            SELECT
                smp.*,
                r.grade AS race_grade,
                r.thumbnail_id AS race_thumbnail_id
            FROM single_mode_program smp
            LEFT JOIN race_instance ri ON smp.race_instance_id = ri.id
            LEFT JOIN race r ON ri.race_id = r.id;
            """
        )
        rows = cursor.fetchall()
        if not rows:
            return {}
        columns = get_columns(cursor)
        races = rows_to_dict(rows, columns)
        return {race["id"]: race for race in races}
    except sqlite3.OperationalError as e:
        logger.error(f"get_program_id_dict failed: {e}\n{traceback.format_exc()}")
        return {}


def _query_skill_id_dict(cursor):
    try:
        cursor.execute(
            "SELECT id, group_id, rarity FROM skill_data ORDER BY group_rate DESC;"
        )
        rows = cursor.fetchall()
    except sqlite3.OperationalError as e:
        logger.error(f"get_skill_id_dict failed: {e}\n{traceback.format_exc()}")
        util.show_error_box_no_report(
            "Error",
            "Failed to read the master.mdb file.<br>Try restarting Uma Launcher after the game updates.<br>Uma Launcher will now close.",
        )
        if gui.THREADER:
            gui.THREADER.stop()
        return {}

    result = {}
    for skill_id, group_id, rarity in rows:
        skill_key = (group_id, rarity)
        if skill_key not in result:
            result[skill_key] = skill_id
    return result


def _query_single_mode_unique_chara_dict(cursor):
    cursor.execute("SELECT scenario_id, partner_id, chara_id FROM single_mode_unique_chara;")
    result = {}
    for scenario_id, partner_id, chara_id in cursor.fetchall():
        result.setdefault(scenario_id, {})[partner_id] = chara_id
    return result


def _query_catalog_bundle(cursor):
    cursor.execute(
        """SELECT id, group_id, rarity, group_rate, skill_category, disp_order
        FROM skill_data"""
    )
    skill_rows = cursor.fetchall()
    cursor.execute(
        """SELECT cd.id, ass.skill_id, ass.need_rank
        FROM card_data cd
        JOIN available_skill_set ass
          ON cd.available_skill_set_id = ass.available_skill_set_id"""
    )
    card_rows = cursor.fetchall()
    try:
        cursor.execute(
            """SELECT smhg.support_card_id,
                      smhg.hint_value_1,
                      td.text,
                      smhg.hint_value_2,
                      sd.group_id,
                      sd.rarity,
                      sd.group_rate,
                      sd.disp_order
               FROM single_mode_hint_gain smhg
               JOIN skill_data sd
                 ON sd.id = smhg.hint_value_1
               JOIN text_data td
                 ON td.category = 47
                AND td."index" = smhg.hint_value_1
               WHERE smhg.hint_gain_type = 0
               ORDER BY smhg.support_card_id, smhg.hint_group, smhg.id"""
        )
        support_hint_rows = cursor.fetchall()
    except sqlite3.OperationalError:
        # Some test fixtures and older master-data snapshots do not
        # contain the support hint catalog. The other hot-query
        # catalogs remain useful and should still be published.
        support_hint_rows = []

    skill_catalog = {}
    skills_by_group = {}
    skills_by_group_rarity = {}
    for skill_id, group_id, rarity, group_rate, category, disp_order in skill_rows:
        skill_catalog[skill_id] = (
            group_id,
            rarity,
            group_rate,
            category,
            disp_order,
        )
        if group_rate is not None and group_rate > 0:
            group_row = (group_rate, skill_id, category)
            skills_by_group.setdefault(group_id, []).append(group_row)
            skills_by_group_rarity.setdefault((group_id, rarity), []).append(group_row)

    for group_rows in skills_by_group.values():
        group_rows.sort(key=lambda row: (row[0], row[1]))
    for group_rows in skills_by_group_rarity.values():
        group_rows.sort(key=lambda row: (row[0], row[1]))

    card_inherent_skills = {}
    for card_id, skill_id, need_rank in card_rows:
        card_inherent_skills.setdefault(card_id, []).append((skill_id, need_rank))

    support_hint_pool_dict = {}
    for (
        support_card_id,
        skill_id,
        name,
        granted_level,
        group_id,
        rarity,
        group_rate,
        display_order,
    ) in support_hint_rows:
        entry = {
            "skill_id": skill_id,
            "name": name.replace("\\n", "") if isinstance(name, str) else name,
            "granted_level": granted_level,
            "group_id": group_id,
            "rarity": rarity,
            "group_rate": group_rate,
            "display_order": display_order,
        }
        support_hint_pool_dict.setdefault(support_card_id, []).append(entry)
    support_hint_pool_dict = {
        support_card_id: tuple(entries)
        for support_card_id, entries in support_hint_pool_dict.items()
    }

    return (
        skill_catalog,
        skills_by_group,
        skills_by_group_rarity,
        card_inherent_skills,
        support_hint_pool_dict,
    )


def _publish_query_catalogs(bundle, fingerprint):
    global _QUERY_CATALOG_FINGERPRINT
    global _SKILL_CATALOG
    global _SKILLS_BY_GROUP
    global _SKILLS_BY_GROUP_RARITY
    global _CARD_INHERENT_SKILLS
    global _SUPPORT_HINT_POOL_DICT

    (
        _SKILL_CATALOG,
        _SKILLS_BY_GROUP,
        _SKILLS_BY_GROUP_RARITY,
        _CARD_INHERENT_SKILLS,
        _SUPPORT_HINT_POOL_DICT,
    ) = bundle
    _QUERY_CATALOG_FINGERPRINT = fingerprint


def _refresh_query_catalogs(force=False, fingerprint=None, cursor=None):
    """Load frequently queried skill/card data through one SQLite connection."""
    with _MDB_CACHE_LOCK:
        if not force and _QUERY_CATALOG_FINGERPRINT is not None:
            return
        if fingerprint is None:
            fingerprint = _get_db_fingerprint()

        if cursor is not None:
            bundle = _query_catalog_bundle(cursor)
        else:
            with Connection() as (_, local_cursor):
                bundle = _query_catalog_bundle(local_cursor)

        _publish_query_catalogs(bundle, fingerprint)


def _reset_lazy_caches():
    global _UAF_REQUIRED_RANK_CACHE
    global _UAF_TRAINING_EFFECTS_CACHE
    global _COOKING_SUCCESS_ODDS_CACHE
    global _COOKING_POWER_DATA_CACHE
    global _COOKING_VEG_MAX_CACHE
    global _SUPPORT_CARD_RACE_BONUS_CACHE

    _UAF_REQUIRED_RANK_CACHE = None
    _UAF_TRAINING_EFFECTS_CACHE = None
    _COOKING_SUCCESS_ODDS_CACHE = None
    _COOKING_POWER_DATA_CACHE = None
    _COOKING_VEG_MAX_CACHE = None
    _SUPPORT_CARD_RACE_BONUS_CACHE = None
    _EVENT_TITLES_CACHE.clear()


GL_SQUARE_DICT = {}


def _query_gl_square_dict(cursor):
    cursor.execute(
        """
        SELECT
            s.id,
            title.text,
            effect.text,
            s.square_type,
            s.perf_type_1, s.perf_value_1,
            s.perf_type_2, s.perf_value_2,
            s.perf_type_3, s.perf_value_3,
            s.perf_type_4, s.perf_value_4,
            s.perf_type_5, s.perf_value_5,
            bonus.master_bonus_type_value
        FROM single_mode_live_square s
        LEFT JOIN text_data title
            ON title."index" = s.square_title_text_id
            AND title.category = 209
        LEFT JOIN text_data effect
            ON effect."index" = s.master_bonus_id
            AND effect.category = 207
        LEFT JOIN single_mode_live_master_bonus bonus
            ON bonus.id = s.master_bonus_id
        """
    )
    squares = {}
    token_list = constants.GL_TOKEN_LIST
    token_count = len(token_list)
    for row in cursor.fetchall():
        cost = {token: 0 for token in token_list}
        for offset in range(4, 14, 2):
            performance_type = row[offset]
            if 1 <= performance_type <= token_count:
                cost[token_list[performance_type - 1]] = row[offset + 1]
        squares[row[0]] = {
            "name": row[1] or f"Square {row[0]}",
            "effect": row[2] or "",
            "type": row[3],
            "cost": cost,
            "song_id": row[14] if row[3] == 4 else None,
        }
    return squares


def get_gl_square_dict(force=False):
    global GL_SQUARE_DICT
    with _MDB_CACHE_LOCK:
        if force or not GL_SQUARE_DICT:
            with Connection() as (_, cursor):
                GL_SQUARE_DICT = _load_optional_query(_query_gl_square_dict, cursor, {})
        return GL_SQUARE_DICT


def _load_optional_query(loader, cursor, fallback):
    try:
        return loader(cursor)
    except sqlite3.OperationalError as exc:
        logger.debug(f"Optional master.mdb query {loader.__name__} skipped: {exc}")
        return fallback


def update_mdb_cache(force=False):
    """Refresh all master-data caches atomically over a single SQLite connection.

    The lock covers the fingerprint check and the complete refresh so the two
    CarrotBlender startup paths cannot both perform the same expensive reload.
    Readers never observe empty intermediate caches because fresh dicts are
    swapped in only after all queries complete.
    """
    global _MDB_CACHE_FINGERPRINT
    global CHARA_NAME_DICT
    global STATUS_NAME_DICT
    global OUTFIT_NAME_DICT
    global SKILL_NAME_DICT
    global SUPPORT_NAME_DICT
    global RACE_PROGRAM_NAME_DICT
    global RACE_NAME_DICT
    global SKILL_COSTS_DICT
    global SUPPORT_CARD_DICT
    global RACE_DISTANCE_DICT
    global RACE_SURFACE_DICT
    global GROUP_CARD_EFFECT_IDS
    global PROGRAM_ID_DICT
    global SKILL_ID_DICT
    global SINGLE_MODE_UNIQUE_CHARA_DICT
    global GL_SQUARE_DICT

    with _MDB_CACHE_LOCK:
        fingerprint = _get_db_fingerprint()
        if not force and fingerprint == _MDB_CACHE_FINGERPRINT:
            logger.debug("master.mdb is unchanged; keeping cached data.")
            return False

        logger.info("Reloading cached dicts.")
        with Connection() as (_, cursor):
            chara_name_dict = _load_optional_query(lambda c: _query_text_category(c, 170), cursor, {})
            status_name_dict = _load_optional_query(lambda c: _query_text_category(c, 142), cursor, {})
            outfit_name_dict = _load_optional_query(lambda c: _query_text_category(c, 5), cursor, {})
            skill_name_dict = _load_optional_query(lambda c: _query_text_category(c, 47), cursor, {})
            support_name_dict = _load_optional_query(lambda c: _query_text_category(c, 77), cursor, {})
            race_program_name_dict = _load_optional_query(_query_race_program_name_dict, cursor, {})
            skill_costs_dict = _load_optional_query(_query_skill_costs_dict, cursor, {})
            support_card_dict = _load_optional_query(_query_support_card_dict, cursor, {})
            race_distance_dict, race_surface_dict = _load_optional_query(
                _query_race_course_dicts, cursor, ({}, {})
            )
            group_card_effect_ids = _query_group_card_effect_ids(cursor)
            program_id_dict = _query_program_id_dict(cursor)
            skill_id_dict = _query_skill_id_dict(cursor)
            unique_chara_dict = _load_optional_query(_query_single_mode_unique_chara_dict, cursor, {})
            gl_square_dict = _load_optional_query(_query_gl_square_dict, cursor, {})
            catalog_bundle = _query_catalog_bundle(cursor)

        CHARA_NAME_DICT = chara_name_dict
        STATUS_NAME_DICT = status_name_dict
        OUTFIT_NAME_DICT = outfit_name_dict
        SKILL_NAME_DICT = skill_name_dict
        SUPPORT_NAME_DICT = support_name_dict
        RACE_PROGRAM_NAME_DICT = race_program_name_dict
        RACE_NAME_DICT = race_program_name_dict
        SKILL_COSTS_DICT = skill_costs_dict
        SUPPORT_CARD_DICT = support_card_dict
        RACE_DISTANCE_DICT = race_distance_dict
        RACE_SURFACE_DICT = race_surface_dict
        GROUP_CARD_EFFECT_IDS = group_card_effect_ids
        PROGRAM_ID_DICT = program_id_dict
        SKILL_ID_DICT = skill_id_dict
        SINGLE_MODE_UNIQUE_CHARA_DICT = unique_chara_dict
        GL_SQUARE_DICT = gl_square_dict
        _publish_query_catalogs(catalog_bundle, fingerprint)
        _reset_lazy_caches()
        _MDB_CACHE_FINGERPRINT = fingerprint
        return True


def get_support_hint_pool_dict(force=False):
    """Return display-ready hint pools keyed by the exact support-card ID."""
    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs(force=force)
        return _SUPPORT_HINT_POOL_DICT


def _get_event_titles_default(cursor, story_id):
    cursor.execute(
        'SELECT text FROM text_data WHERE category = 181 AND "index" = ? LIMIT 1',
        (story_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return [None]
    return [row[0]]


def _get_event_titles_special(cursor, story_id, card_id):
    # Determine if it's a L'Arc special outfit event.
    event_titles = _get_event_titles_default(cursor, story_id)

    cursor.execute(
        "SELECT event_title_dress_icon FROM single_mode_story_data WHERE story_id = ? AND card_id = ? LIMIT 1",
        (story_id, card_id),
    )
    row = cursor.fetchone()
    if row is None or row[0] == 0:
        return event_titles

    dress_icon = row[0]
    cursor.execute(
        "SELECT story_id FROM single_mode_story_data WHERE event_title_dress_icon = ? ORDER BY id",
        (dress_icon,),
    )
    rows = cursor.fetchall()
    if not rows:
        return event_titles

    default_ids = []
    larc_ids = []
    for (candidate_id,) in rows:
        str_id = str(candidate_id)
        if str_id.startswith("40"):
            larc_ids.append(str_id)
        elif str_id.startswith("50"):
            default_ids.append(str_id)

    # Scenario stories also use 40-prefixed IDs. Some dress-icon groups
    # therefore have no corresponding default 50-prefixed story at all;
    # they are not L'Arc outfit variants and must keep their own title.
    if not default_ids:
        return event_titles

    try:
        index = larc_ids.index(str(story_id)) % len(default_ids)
    except ValueError:
        return event_titles

    event_titles.extend(_get_event_titles_default(cursor, default_ids[index]))
    return event_titles


def _convert_short_story_id(cursor, story_id):
    cursor.execute(
        "SELECT story_id FROM single_mode_story_data WHERE short_story_id = ? LIMIT 1",
        (story_id,),
    )
    row = cursor.fetchone()
    return row[0] if row is not None else story_id


def convert_short_story_id(story_id):
    with Connection() as (_, cursor):
        return _convert_short_story_id(cursor, story_id)


def get_event_titles(story_id, card_id):
    cache_key = (story_id, card_id)
    with _MDB_CACHE_LOCK:
        cached = _EVENT_TITLES_CACHE.get(cache_key)
        if cached is not None:
            return list(cached)

    with Connection() as (_, cursor):
        resolved_story_id = _convert_short_story_id(cursor, story_id)
        if str(resolved_story_id).startswith("40"):
            event_titles = _get_event_titles_special(cursor, resolved_story_id, card_id)
        else:
            event_titles = _get_event_titles_default(cursor, resolved_story_id)

    event_titles = [
        event_title.replace("\\n", " ")
        for event_title in event_titles
        if event_title
    ]

    if not event_titles:
        event_titles = ["NO EVENT TITLE"]
        logger.warning(f"Event title not found for story_id: {resolved_story_id}")
    else:
        with _MDB_CACHE_LOCK:
            if len(_EVENT_TITLES_CACHE) >= 2048:
                _EVENT_TITLES_CACHE.clear()
            _EVENT_TITLES_CACHE[cache_key] = tuple(event_titles)

    return event_titles


def get_skill_rarity(skill_id):
    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs()
        skill_data = _SKILL_CATALOG.get(skill_id)
        return skill_data[_SKILL_RARITY] if skill_data else 1


def get_race_program_name_dict(force=False):
    global RACE_PROGRAM_NAME_DICT, RACE_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not RACE_PROGRAM_NAME_DICT:
            with Connection() as (_, cursor):
                RACE_PROGRAM_NAME_DICT = _query_race_program_name_dict(cursor)
                RACE_NAME_DICT = RACE_PROGRAM_NAME_DICT
        return RACE_PROGRAM_NAME_DICT


def get_race_name_dict(force=False):
    return get_race_program_name_dict(force=force)


def get_skill_costs_dict(force=False):
    global SKILL_COSTS_DICT
    with _MDB_CACHE_LOCK:
        if force or not SKILL_COSTS_DICT:
            with Connection() as (_, cursor):
                SKILL_COSTS_DICT = _query_skill_costs_dict(cursor)
        return SKILL_COSTS_DICT


def get_status_name_dict(force=False):
    global STATUS_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not STATUS_NAME_DICT:
            with Connection() as (_, cursor):
                STATUS_NAME_DICT = _query_text_category(cursor, 142)
        return STATUS_NAME_DICT


def get_outfit_name_dict(force=False):
    global OUTFIT_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not OUTFIT_NAME_DICT:
            with Connection() as (_, cursor):
                OUTFIT_NAME_DICT = _query_text_category(cursor, 5)
        return OUTFIT_NAME_DICT


def get_skill_name_dict(force=False):
    global SKILL_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not SKILL_NAME_DICT:
            with Connection() as (_, cursor):
                SKILL_NAME_DICT = _query_text_category(cursor, 47)
        return SKILL_NAME_DICT


def get_support_name_dict(force=False):
    global SUPPORT_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not SUPPORT_NAME_DICT:
            with Connection() as (_, cursor):
                SUPPORT_NAME_DICT = _query_text_category(cursor, 77)
        return SUPPORT_NAME_DICT


def get_support_card_dict(force=False):
    global SUPPORT_CARD_DICT
    with _MDB_CACHE_LOCK:
        if force or not SUPPORT_CARD_DICT:
            with Connection() as (_, cursor):
                SUPPORT_CARD_DICT = _query_support_card_dict(cursor)
        return SUPPORT_CARD_DICT


def get_support_card_type(support_data):
    return constants.SUPPORT_CARD_TYPE_DICT[(support_data[1], support_data[2])]


def get_chara_name_dict(force=False):
    global CHARA_NAME_DICT
    with _MDB_CACHE_LOCK:
        if force or not CHARA_NAME_DICT:
            with Connection() as (_, cursor):
                CHARA_NAME_DICT = _query_text_category(cursor, 170)
        return CHARA_NAME_DICT


def _ensure_race_course_dicts(force=False):
    global RACE_DISTANCE_DICT, RACE_SURFACE_DICT
    with _MDB_CACHE_LOCK:
        if force or not RACE_DISTANCE_DICT or not RACE_SURFACE_DICT:
            with Connection() as (_, cursor):
                RACE_DISTANCE_DICT, RACE_SURFACE_DICT = _query_race_course_dicts(cursor)


def get_race_distance_dict(force=False):
    _ensure_race_course_dicts(force=force)
    return RACE_DISTANCE_DICT


def get_race_surface_dict(force=False):
    _ensure_race_course_dicts(force=force)
    return RACE_SURFACE_DICT


def get_group_card_effect_ids(force=False):
    global GROUP_CARD_EFFECT_IDS
    with _MDB_CACHE_LOCK:
        if force or not GROUP_CARD_EFFECT_IDS:
            with Connection() as (_, cursor):
                rows = _query_group_card_effect_ids(cursor)
                if rows:
                    GROUP_CARD_EFFECT_IDS = rows
        return GROUP_CARD_EFFECT_IDS


def get_program_id_grade(program_id):
    program_data = get_program_id_data(program_id)
    return program_data.get("race_grade") if program_data else None


def get_program_id_dict(force=False):
    global PROGRAM_ID_DICT
    with _MDB_CACHE_LOCK:
        if force or not PROGRAM_ID_DICT:
            with Connection() as (_, cursor):
                PROGRAM_ID_DICT = _query_program_id_dict(cursor)
        return PROGRAM_ID_DICT


def get_program_id_data(program_id):
    return get_program_id_dict().get(program_id)


def get_skill_id_dict(force=False):
    global SKILL_ID_DICT
    with _MDB_CACHE_LOCK:
        if force or not SKILL_ID_DICT:
            with Connection() as (_, cursor):
                SKILL_ID_DICT = _query_skill_id_dict(cursor)
        return SKILL_ID_DICT


def _load_support_card_race_bonus_cache():
    global _SUPPORT_CARD_RACE_BONUS_CACHE
    with _MDB_CACHE_LOCK:
        if _SUPPORT_CARD_RACE_BONUS_CACHE is not None:
            return _SUPPORT_CARD_RACE_BONUS_CACHE

        cards = {}
        effects = {}
        uniques = {}
        with Connection() as (_, cur):
            cur.execute("SELECT id, rarity, effect_id FROM support_card_data")
            for cid, rarity, effect_id in cur.fetchall():
                cards[cid] = (rarity, effect_id if effect_id != 0 else cid)

            cur.execute(
                """SELECT id, init, limit_lv5, limit_lv10, limit_lv15, limit_lv20,
                          limit_lv25, limit_lv30, limit_lv35, limit_lv40, limit_lv45, limit_lv50
                   FROM support_card_effect_table
                   WHERE type = 15"""
            )
            for row in cur.fetchall():
                effects[row[0]] = row[1:]

            try:
                cur.execute("SELECT * FROM support_card_unique_effect")
                u_rows = cur.fetchall()
                if u_rows:
                    col_names = [desc[0] for desc in cur.description]
                    col_index = {name: idx for idx, name in enumerate(col_names)}
                    id_idx = col_index.get("id")
                    lv_idx = col_index.get("lv")
                    pair_indices = [
                        (col_index[f"type_{i}"], col_index[f"value_{i}"])
                        for i in range(5)
                        if f"type_{i}" in col_index and f"value_{i}" in col_index
                    ]
                    if id_idx is not None:
                        for u_row in u_rows:
                            bonus = sum(
                                u_row[v_idx] or 0
                                for t_idx, v_idx in pair_indices
                                if u_row[t_idx] == 15
                            )
                            if bonus:
                                uniques[u_row[id_idx]] = (
                                    u_row[lv_idx] if lv_idx is not None and u_row[lv_idx] is not None else 0,
                                    bonus,
                                )
            except sqlite3.OperationalError:
                pass

        _SUPPORT_CARD_RACE_BONUS_CACHE = (cards, effects, uniques)
        return _SUPPORT_CARD_RACE_BONUS_CACHE


def get_deck_race_bonus(deck_array):
    if not deck_array:
        return 0

    cards, effects, uniques = _load_support_card_race_bonus_cache()
    total_rb = 0
    for card in deck_array:
        cid = card.get("support_card_id")
        if not cid:
            continue
        card_meta = cards.get(cid)
        if not card_meta:
            continue

        rarity, effect_id = card_meta
        lb = card.get("limit_break_count", 0)
        max_lv = _SUPPORT_BASE_LEVELS.get(rarity, 30) + (5 * lb)

        rb_value = 0
        effect_row = effects.get(effect_id)
        if effect_row:
            for col_lv, val in zip(_RACE_BONUS_LIMIT_LEVELS, effect_row):
                if col_lv > max_lv:
                    break
                if val != -1:
                    rb_value = val

        unique_entry = uniques.get(cid)
        if unique_entry and max_lv >= unique_entry[0]:
            rb_value += unique_entry[1]

        total_rb += rb_value

    return total_rb


def get_card_inherent_skills(card_id, level=99):
    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs()
        return [
            skill_id
            for skill_id, need_rank in _CARD_INHERENT_SKILLS.get(card_id, ())
            if need_rank is not None and need_rank <= level
        ]


def determine_skill_id_from_group_id(group_id, rarity, skills_id_list):
    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs()
        rows = _SKILLS_BY_GROUP_RARITY.get((group_id, rarity), ())

    if not rows:
        return None

    skill_id = None
    skill_category = None

    for _, row_skill_id, row_skill_category in rows:
        skill_id = row_skill_id
        skill_category = row_skill_category

        if skill_id not in skills_id_list:
            break

    # Uniques
    if skill_id is not None and skill_category == 5 and 100000 <= skill_id < 300000:
        skill_id += 800000

    return skill_id


def get_prerequisite_skill_ids(skill_id):
    true_id = skill_id
    if 900000 <= true_id < 1000000:
        true_id -= 800000

    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs()
        skill_data = _SKILL_CATALOG.get(true_id)
        if not skill_data:
            return []

        group_id = skill_data[_SKILL_GROUP_ID]
        group_rate = skill_data[_SKILL_GROUP_RATE]
        if group_rate is None:
            return []
        rows = [
            row
            for row in _SKILLS_BY_GROUP.get(group_id, ())
            if row[0] < group_rate
        ]

    prereqs = []
    for _, pid, pcat in rows:
        if pcat == 5 and 100000 <= pid < 300000:
            pid += 800000
        prereqs.append(pid)

    return prereqs


def get_next_skill_id_in_chain(skill_id):
    """Return the next positive-rate skill defined by the same master group."""
    true_id = skill_id
    if 900000 <= true_id < 1000000:
        true_id -= 800000

    with _MDB_CACHE_LOCK:
        _refresh_query_catalogs()
        skill_data = _SKILL_CATALOG.get(true_id)
        if not skill_data:
            return None

        group_id = skill_data[_SKILL_GROUP_ID]
        group_rate = skill_data[_SKILL_GROUP_RATE]
        if group_rate is None:
            return None

        next_row = next(
            (
                row
                for row in _SKILLS_BY_GROUP.get(group_id, ())
                if row[0] > group_rate
            ),
            None,
        )

    if next_row is None:
        return None

    _, next_id, next_category = next_row
    if next_category == 5 and 100000 <= next_id < 300000:
        next_id += 800000
    return next_id


def get_uaf_required_rank_for_turn(force=False):
    global _UAF_REQUIRED_RANK_CACHE
    with _MDB_CACHE_LOCK:
        if force or _UAF_REQUIRED_RANK_CACHE is None:
            try:
                with Connection() as (_, cursor):
                    cursor.execute("SELECT turn, win_sport_rank FROM single_mode_sport_competition")
                    _UAF_REQUIRED_RANK_CACHE = tuple(cursor.fetchall())
            except sqlite3.OperationalError:
                _UAF_REQUIRED_RANK_CACHE = ()
        if not _UAF_REQUIRED_RANK_CACHE:
            return None
        return list(_UAF_REQUIRED_RANK_CACHE)


def get_uaf_training_effects(force=False):
    global _UAF_TRAINING_EFFECTS_CACHE
    with _MDB_CACHE_LOCK:
        if force or _UAF_TRAINING_EFFECTS_CACHE is None:
            try:
                with Connection() as (_, cursor):
                    cursor.execute("SELECT id, effect_value_2 FROM single_mode_sport_compe_effect")
                    _UAF_TRAINING_EFFECTS_CACHE = dict(cursor.fetchall())
            except sqlite3.OperationalError:
                _UAF_TRAINING_EFFECTS_CACHE = {}
        if not _UAF_TRAINING_EFFECTS_CACHE:
            return None
        return _UAF_TRAINING_EFFECTS_CACHE


def get_cooking_success_rate(power: int) -> int:
    global _COOKING_SUCCESS_ODDS_CACHE
    with _MDB_CACHE_LOCK:
        if _COOKING_SUCCESS_ODDS_CACHE is None:
            try:
                with Connection() as (_, cursor):
                    cursor.execute("SELECT power_min, power_max, success_rate FROM single_mode_cook_success_odds")
                    _COOKING_SUCCESS_ODDS_CACHE = tuple(cursor.fetchall())
            except sqlite3.OperationalError:
                _COOKING_SUCCESS_ODDS_CACHE = ()
        odds = _COOKING_SUCCESS_ODDS_CACHE

    for power_min, power_max, success_rate in odds:
        if power_min <= power <= power_max:
            return success_rate
    return 0


def get_cooking_tasting_success_thresholds(turn_num: int) -> list[int]:
    global _COOKING_POWER_DATA_CACHE
    with _MDB_CACHE_LOCK:
        if _COOKING_POWER_DATA_CACHE is None:
            try:
                with Connection() as (_, cursor):
                    cursor.execute("SELECT turn_num, success_num, great_success_num FROM single_mode_cook_power_data")
                    _COOKING_POWER_DATA_CACHE = tuple(cursor.fetchall())
            except sqlite3.OperationalError:
                _COOKING_POWER_DATA_CACHE = ()
        rows = _COOKING_POWER_DATA_CACHE

    for row_turn, success_num, great_success_num in rows:
        if turn_num < row_turn:
            return [success_num, great_success_num]
    return [0, 0]


def get_cooking_vegetable_max_count(veg_id: int, veg_lv: int) -> int:
    global _COOKING_VEG_MAX_CACHE
    with _MDB_CACHE_LOCK:
        if _COOKING_VEG_MAX_CACHE is None:
            try:
                with Connection() as (_, cursor):
                    cursor.execute(
                        """
                        SELECT l.facility_id, l.facility_lv, e.effect_value_2
                        FROM single_mode_cook_garden_effect e
                        JOIN single_mode_cook_garden_level l
                          ON l.effect_group_id = e.effect_group_id
                        WHERE e.effect_type = 110
                        """
                    )
                    _COOKING_VEG_MAX_CACHE = {
                        (facility_id, facility_lv): effect_value_2
                        for facility_id, facility_lv, effect_value_2 in cursor.fetchall()
                    }
            except sqlite3.OperationalError:
                _COOKING_VEG_MAX_CACHE = {}
        cache = _COOKING_VEG_MAX_CACHE

    return cache.get((veg_id, veg_lv), 0)


def get_single_mode_unique_chara_dict(force=False):
    global SINGLE_MODE_UNIQUE_CHARA_DICT
    with _MDB_CACHE_LOCK:
        if force or not SINGLE_MODE_UNIQUE_CHARA_DICT:
            with Connection() as (_, cursor):
                SINGLE_MODE_UNIQUE_CHARA_DICT = _query_single_mode_unique_chara_dict(cursor)
        return SINGLE_MODE_UNIQUE_CHARA_DICT


UPDATE_FUNCS = [
    get_chara_name_dict,
    get_race_program_name_dict,
    get_status_name_dict,
    get_outfit_name_dict,
    get_skill_name_dict,
    get_support_name_dict,
    get_support_card_dict,
    get_group_card_effect_ids,
    get_skill_id_dict,
    get_single_mode_unique_chara_dict,
    get_program_id_dict,
    get_race_distance_dict,
    get_race_surface_dict,
    get_skill_costs_dict,
]
