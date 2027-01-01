#!/usr/bin/env python3
"""
SgsEval Pro - Monte Carlo Battle Simulator for 王者荣耀同人三国杀 DIY (46 generals)
Runs both 1v1 Round-Robin and 2v2 Team Skirmish simulations with faithful skill logic.
Outputs detailed win-rate metrics, 95% confidence intervals, combat telemetry, and
comparison vs legacy CVE estimates to mc_results.json.
"""
import json
import math
import random
import time
from collections import defaultdict

SUITS = ('S', 'H', 'C', 'D')  # ♠, ♥, ♣, ♦

def is_red(card):
    return card[0] in ('H', 'D')

def is_black(card):
    return card[0] in ('S', 'C')

def card_cat(name):
    if name in ('杀', '火杀', '雷杀', '闪', '桃', '酒', '毒'):
        return 'basic'
    if name in ('武器', '防具', '+1马', '-1马', '连弩', '八卦', '仁王', '藤甲'):
        return 'equip'
    return 'trick'

def is_slash(name):
    return name in ('杀', '火杀', '雷杀')

def is_normal_trick(name):
    return name in ('无中生有', '过河拆桥', '顺手牵羊', '决斗', '南蛮入侵', '万箭齐发', '火攻', '桃园结义', '铁索连环')

def build_deck():
    spec = [
        ('杀', 30, 'basic'),
        ('火杀', 5, 'basic'),
        ('雷杀', 9, 'basic'),
        ('闪', 24, 'basic'),
        ('桃', 12, 'basic'),
        ('酒', 5, 'basic'),
        ('毒', 5, 'basic'),
        ('无中生有', 4, 'trick'),
        ('过河拆桥', 6, 'trick'),
        ('顺手牵羊', 5, 'trick'),
        ('决斗', 3, 'trick'),
        ('南蛮入侵', 3, 'trick'),
        ('万箭齐发', 1, 'trick'),
        ('无懈可击', 7, 'trick'),
        ('火攻', 3, 'trick'),
        ('桃园结义', 1, 'trick'),
        ('刮骨疗毒', 3, 'trick'),
        ('铁索连环', 6, 'trick'),
        ('乐不思蜀', 3, 'delay'),
        ('兵粮寸断', 2, 'delay'),
        ('连弩', 2, 'weapon'),
        ('武器', 10, 'weapon'),
        ('八卦', 2, 'armor'),
        ('仁王', 2, 'armor'),
        ('藤甲', 2, 'armor'),
        ('+1马', 3, 'plus1'),
        ('-1马', 3, 'minus1'),
    ]
    deck = []
    idx = 0
    for name, count, _ in spec:
        for _ in range(count):
            deck.append((SUITS[idx % 4], (idx % 13) + 1, name))
            idx += 1
    random.shuffle(deck)
    return deck


class Player:
    __slots__ = (
        'id', 'name', 'faction', 'hp', 'max_hp', 'team', 'seat',
        'hand', 'weapon', 'armor', 'plus1', 'minus1', 'weapon_sealed',
        'delays', 'alive', 'flipped', 'chained', 'shield',
        'used_slash', 'extra_slash', 'drunk', 'last_color', 'last_rank',
        'once_turn', 'once_play', 'once_round', 'limited_used',
        'tokens', 'charge', 'marks', 'state',
        'dmg_dealt', 'dmg_taken', 'cards_drawn', 'kills', 'turns', 'mitigated',
        'awakened', 'dead_round', 'fu_sang', 'cur_faction', 'level', 'mission', 'role', 'known_rebel', 'known_loyal', 'checked_non_rebel'
    )
    def __init__(self, gid, name, faction, hp, team, seat):
        self.id = gid
        self.name = name
        self.faction = faction
        self.hp = hp
        self.max_hp = hp
        self.team = team
        self.seat = seat
        self.hand = []
        self.weapon = None
        self.armor = None
        self.plus1 = None
        self.minus1 = None
        self.weapon_sealed = False
        self.delays = []
        self.alive = True
        self.flipped = False
        self.chained = False
        self.shield = 0
        self.used_slash = 0
        self.extra_slash = 0
        self.drunk = False
        self.last_color = None
        self.last_rank = 0
        self.once_turn = set()
        self.once_play = set()
        self.once_round = set()
        self.limited_used = set()
        self.tokens = defaultdict(list)
        self.charge = 0
        self.marks = defaultdict(int)
        self.state = {}
        self.dmg_dealt = 0
        self.dmg_taken = 0
        self.cards_drawn = 0
        self.kills = 0
        self.turns = 0
        self.mitigated = 0
        self.awakened = False
        self.dead_round = 0
        self.fu_sang = gid in ('wzry-053', 'wzry-054', 'wzry-055', 'wzry-056')
        self.cur_faction = faction
        self.level = 1
        self.mission = 'active'
        self.role = None
        self.known_rebel = False
        self.known_loyal = False
        self.checked_non_rebel = False

    def equip_count(self):
        return (1 if self.weapon else 0) + (1 if self.armor else 0) + (1 if self.plus1 else 0) + (1 if self.minus1 else 0)

    def total_cards(self):
        return len(self.hand) + self.equip_count()

    def attack_range(self):
        if self.id == 'wzry-045':
            return 1 + self.marks['日']
        if self.weapon:
            if self.weapon[2] == '连弩':
                return 1
            return 2 if (self.weapon[1] % 2 == 0) else 3
        return 1

    def hand_limit(self):
        lim = max(0, max(0, self.hp) - len(self.tokens['械_武将']))
        # 明世隐【临卦】黑色“卦”：其手牌上限-1
        if any(is_black(c) for c in self.tokens['卦']):
            lim -= 1
        return max(0, lim)



HERO_THREAT = {}  # updated across greedy self-play iterations (default 1.0)

def get_threat(gid):
    return HERO_THREAT.get(gid, 1.0)

def target_value(game, src, tgt, card_name='杀', est_dmg=1):
    """Greedy utility score for attacking/targeting enemy tgt with card_name."""
    v = 2.0 * get_threat(tgt.id)
    if tgt.hp <= est_dmg:
        v += 6.0  # lethal finish priority
        if game.mode != 'team' and tgt.known_rebel:
            v += 3.0  # kill revealed rebel -> draw 3 cards
    elif tgt.hp == 2:
        v += 1.5
    # Low hand = harder to dodge
    if card_name in ('杀', '火杀', '雷杀', '万箭齐发', '决斗'):
        v += max(0, 3 - len(tgt.hand)) * 0.55
    # Armor / mitigation awareness (avoid wasting attacks into hard counters)
    if card_name == '杀':
        if tgt.id == 'wzry-037':
            return -10.0  # 虞姬 immune to normal 杀
        if tgt.armor and tgt.armor[2] == '藤甲' and not game.has_black_gua(tgt):
            return -8.0
    if card_name in ('杀', '火杀', '雷杀') and tgt.armor and tgt.armor[2] == '仁王' and not game.has_black_gua(tgt):
        # checked at call site for black
        v -= 0.8
    if tgt.armor and tgt.armor[2] == '藤甲' and card_name == '火杀' and not game.has_black_gua(tgt):
        v += 4.0  # fire bonus!
    if tgt.id == 'wzry-019' and tgt.tokens['星削']:
        v += 0.6
    if tgt.tokens['灵']:
        v -= 0.7 * min(2, len(tgt.tokens['灵']))
    if tgt.shield > 0:
        v -= 0.8 * min(2, tgt.shield)
    if game.mode != 'team':
        if src.role == '反贼' and tgt.role == '主公':
            v += 2.2 if tgt.hp <= 3 else 0.7
        elif tgt.known_rebel and src.role in ('主公', '忠臣'):
            v += 1.6
    return v

class Game:
    def __init__(self, team_a, team_b, meta_map, max_rounds=24, mode='team', roles=None):
        self.deck = build_deck()
        self.discard = []
        self.players = []
        self.round_num = 1
        self.max_rounds = max_rounds
        self.winner = None
        self.mode = mode  # 'team' | 'id5' | 'id8'
        self.lord = None
        self.cur_turn_player = None
        self.armory = []       # 嬴政【王权】的“王者军械库”
        self.turn_seq = 0      # 每名角色回合的全局序号（每回合限一次类技能用）

        if mode == 'team':
            order = []
            for i in range(max(len(team_a), len(team_b))):
                if i < len(team_a):
                    order.append((team_a[i], 0, None))
                if i < len(team_b):
                    order.append((team_b[i], 1, None))
        else:
            order = [(gid, 0 if r in ('主公', '忠臣') else (1 if r == '反贼' else 2), r) for gid, r in zip(team_a, roles)]

        for seat, (gid, team, role) in enumerate(order):
            m = meta_map[gid]
            hp = m['hp'] + (1 if role == '主公' else 0)
            pl = Player(gid, m['name'], m['faction'], hp, team, seat)
            pl.role = role
            if role == '主公':
                pl.known_loyal = True
                self.lord = pl
            self.players.append(pl)

        if self.mode == 'id8' and self.lord is not None:
            others = [o for o in self.players if o is not self.lord]
            if others:
                inspected = random.choice(others)
                if inspected.role == '反贼':
                    inspected.known_rebel = True
                else:
                    inspected.checked_non_rebel = True

        for p in self.players:
            if p.id == 'wzry-005':
                p.marks['光'] = 2
                p.marks['暗'] = 1
            elif p.id == 'wzry-014':
                p.shield = 1
            elif p.id == 'wzry-017':
                p.tokens['镜像'] = [self.draw_one_raw() for _ in range(3)]
            elif p.id == 'wzry-020':
                p.charge = 1
            elif p.id == 'wzry-035':
                p.state['ao_marks'] = ['火']
            elif p.id == 'wzry-045':
                p.weapon_sealed = True
            elif p.id == 'wzry-047':
                for o in self.players:
                    if o is not p:
                        o.tokens['塔'].append(self.draw_one_raw())
            elif p.id == 'wzry-057':
                p.cur_faction = '战'
            elif p.id == 'wzry-073':
                # 韩信【夺命】：游戏开始时，将牌堆顶十三张牌置于武将牌上，称为“枪”
                p.tokens['枪'] = [self.draw_one_raw() for _ in range(13)]
            self.draw(p, 4, count_stat=False)

        for p in self.players:
            if p.id == 'wzry-070':
                p.state['decree'] = 'attack'   # 王权初始法令：剑为攻
            elif p.id == 'wzry-068':
                p.state['sunquan_melee'] = False
            elif p.id == 'wzry-074':
                # 张良【操纵】：游戏开始时选择一名其他角色并声明一种牌的类别（AI：高威胁敌人 + 基本牌）
                cands_z = self.enemies_of(p)
                if not cands_z:
                    cands_z = [o for o in self.players if o is not p]
                if cands_z:
                    p.state['caozong_target'] = max(cands_z, key=lambda o: (get_threat(o.id), len(o.hand)))
                p.state['caozong_cat'] = 'basic'
                p.state['caozong_draws'] = 0

    def armory_cap(self):
        return max(4, len(self.alive_players()))

    def yingzheng_decree(self):
        """当前生效的王权法令；嬴政阵亡或未上场时返回 None。"""
        for o in self.alive_players():
            if o.id == 'wzry-070':
                return o.state.get('decree')
        return None

    def alive_players(self):
        return [p for p in self.players if p.alive]

    def enemies_of(self, p):
        if self.mode == 'team':
            return [o for o in self.players if o.alive and o.team != p.team]
        others = [o for o in self.players if o.alive and o is not p]
        if not others:
            return []
        r = p.role
        if r == '反贼':
            # No omniscient X-ray: rebels only know the public Lord, revealed loyals, and revealed rebels
            lord_p = [o for o in others if o.role == '主公']
            loyals_p = [o for o in others if o.role != '主公' and o.known_loyal and not o.known_rebel]
            unknown_p = [o for o in others if o.role != '主公' and not o.known_rebel and not o.known_loyal]
            if lord_p and (lord_p[0].hp <= 3 or len(others) <= 4):
                return lord_p + loyals_p
            if loyals_p or lord_p:
                return lord_p + loyals_p
            return unknown_p if unknown_p else others
        if r == '主公':
            known = [o for o in others if o.known_rebel]
            if known: return known
            unknown = [o for o in others if not o.known_loyal and not o.checked_non_rebel]
            if unknown: return unknown
            non_loyal = [o for o in others if not o.known_loyal]
            return non_loyal if non_loyal else others
        if r == '忠臣':
            known = [o for o in others if o.known_rebel]
            if known: return known
            unknown = [o for o in others if o.role != '主公' and not o.known_loyal and not o.checked_non_rebel]
            if unknown: return unknown
            non_loyal = [o for o in others if o.role != '主公' and not o.known_loyal]
            return non_loyal if non_loyal else [o for o in others if o.role != '主公'] or others
        # 内奸: no X-ray; balance using only publicly revealed identities, kill Lord only when 1v1
        if len(others) == 1:
            return others
        rebels = [o for o in others if o.known_rebel]
        loyals = [o for o in others if o.known_loyal and o.role != '主公']
        unknown = [o for o in others if o.role != '主公' and not o.known_rebel and not o.known_loyal]
        if len(rebels) > len(loyals):
            return rebels
        if loyals:
            return loyals
        return unknown if unknown else (rebels if rebels else [o for o in others if o.role != '主公'])

    def allies_of(self, p, include_self=False):
        if self.mode == 'team':
            return [o for o in self.players if o.alive and o.team == p.team and (include_self or o is not p)]
        res = [p] if (include_self and p.alive) else []
        r = p.role
        for o in self.players:
            if not o.alive or o is p: continue
            if r == '反贼' and o.known_rebel and not o.known_loyal:
                res.append(o)
            elif r == '忠臣' and (o.role == '主公' or (o.known_loyal and not o.known_rebel)):
                res.append(o)
            elif r == '主公' and o.known_loyal and not o.known_rebel:
                res.append(o)
        return res

    def draw_one_raw(self):
        if not self.deck:
            if not self.discard:
                return ('S', 7, '杀')
            self.deck = self.discard
            self.discard = []
            random.shuffle(self.deck)
        c = self.deck.pop()
        return c

    def draw(self, p, n, count_stat=True):
        if n <= 0 or not p.alive:
            return []
        got = []
        for _ in range(n):
            c = self.draw_one_raw()
            if c[2] == '毒':
                es = self.enemies_of(p)
                if es:
                    # Hand freshly drawn '毒' to lowest-HP enemy (official rule prevents self HP loss)
                    tgt = min(es, key=lambda x: (x.hp, len(x.hand)))
                    tgt.hand.append(c)
                    got.append(c)
                    continue
            p.hand.append(c)
            got.append(c)
        if count_stat:
            p.cards_drawn += n
        return got

    def judge(self, p):
        c = self.draw_one_raw()
        self.discard.append(c)
        for m in self.alive_players():
            if m.id == 'wzry-002' and p.tokens['械_判定']:
                c = p.tokens['械_判定'].pop()
                self.discard.append(c)
                break
        return c

    def dist(self, a, b):
        if a is b:
            return 0
        if a.id == 'wzry-054' and b.marks['鹰'] > 0:
            return 1
        alive = self.alive_players()
        n = len(alive)
        if n <= 1:
            return 0
        if a not in alive or b not in alive:
            return 99
        ia = alive.index(a)
        ib = alive.index(b)
        d = min((ib - ia) % n, (ia - ib) % n)
        if a.minus1: d -= 1
        if b.plus1: d += 1
        if a.id == 'wzry-012' and a.tokens['伞']: d -= 1
        if b.id == 'wzry-012' and b.tokens['伞']: d += 1
        if a.id == 'wzry-018':
            d -= sum(1 for o in alive if o.tokens['砂'])
        if b.id == 'wzry-018' and a.tokens['砂']: d += 1
        if a.id == 'wzry-035' and a.state.get('ao_skill') == '驾风': d -= 1
        if b.id == 'wzry-035' and b.state.get('ao_skill') == '驾风': d += 1
        if b.id == 'wzry-003': d += b.marks['风']
        if a.id == 'wzry-049': d -= b.marks['霸王']
        for dq in alive:
            if dq.id == 'wzry-046':
                tot_tide = sum(len(o.tokens['潮']) for o in alive)
                if tot_tide > 0:
                    if b is dq and a is not dq: d += tot_tide
                    elif b is not dq and b.tokens['潮']: d += 1
        if a.id == 'wzry-056' and a.state.get('rf_dist', 0):
            d -= a.state['rf_dist']
        return max(1, d)

    # ===== 明世隐“卦”辅助 =====
    def has_red_gua(self, p):
        return any(is_red(c) for c in p.tokens['卦'])

    def has_black_gua(self, p):
        return any(is_black(c) for c in p.tokens['卦'])

    def slash_in_range(self, a, b):
        """红“卦”持有者使用【杀】无距离限制。"""
        if self.has_red_gua(a):
            return True
        return self.in_range(a, b)

    def ming_use_gua_as_dodge(self, p):
        """明世隐可以将场上一张黑色“卦”当【闪】使用或打出。"""
        if p.id != 'wzry-071':
            return False
        for o in self.alive_players():
            for gi, gc in enumerate(o.tokens['卦']):
                if is_black(gc):
                    o.tokens['卦'].pop(gi)
                    self.discard.append(gc)
                    return True
        return False

    # ===== 韩信【夺命】“枪”辅助 =====
    def hanxin_can_duming(self, p):
        return (p.id == 'wzry-073' and p.alive and bool(p.tokens['枪'])
                and p.state.get('duoming_turn', -1) != self.turn_seq)

    def hanxin_play_qiang_dodge(self, p):
        """韩信打出一张“枪”中的【闪】，并结算【夺命】后续。"""
        qi = next((i for i, c in enumerate(p.tokens['枪']) if c[2] == '闪'), None)
        if qi is None:
            return False
        gc = p.tokens['枪'].pop(qi)
        self.discard.append(gc)
        self.record_card_use(p, gc)
        p.state['duoming_turn'] = self.turn_seq
        if p.state.get('in_own_turn'):
            p.shield += 1
        else:
            cur = self.cur_turn_player
            if (cur is not None and cur.alive and cur is not p and cur.team != p.team
                    and self.slash_in_range(p, cur)):
                self.resolve_slash(p, cur, ('S', 7, '杀'), counted=False)
        return True

    def in_range(self, a, b):
        if a is b:
            return False
        if a.id == 'wzry-005' and a.state.get('li_xin') == '辉耀':
            return True
        if self.dist(a, b) <= a.attack_range():
            return True
        # 孙权【统御】：主公技，锁定技，在孙权攻击范围内的角色视为在其他射势力角色的攻击范围内
        if a.id != 'wzry-068' and a.cur_faction == '射':
            sq = next((o for o in self.alive_players() if o.id == 'wzry-068' and o.role == '主公'), None)
            if sq is not None and sq is not a and self.dist(sq, b) <= sq.attack_range():
                return True
        dq = a.state.get('daqiao_range_from')
        if dq and dq.alive and self.dist(dq, b) <= dq.attack_range():
            return True
        return False

    def check_win(self):
        if self.mode == 'team':
            t0 = any(p.alive and p.team == 0 for p in self.players)
            t1 = any(p.alive and p.team == 1 for p in self.players)
            if t0 and not t1:
                self.winner = 0; return True
            if t1 and not t0:
                self.winner = 1; return True
            if not t0 and not t1:
                self.winner = -1; return True
            return False
        alive = self.alive_players()
        if not alive:
            self.winner = -1; return True
        lord_alive = any(o.role == '主公' for o in alive)
        rebels_alive = any(o.role == '反贼' for o in alive)
        spies_alive = any(o.role == '内奸' for o in alive)
        if not lord_alive:
            if len(alive) == 1 and alive[0].role == '内奸':
                self.winner = '内奸'
            else:
                self.winner = '反贼'
            return True
        if not rebels_alive and not spies_alive:
            self.winner = '主忠'
            return True
        return False

    def pop_card(self, p, pred):
        for i, c in enumerate(p.hand):
            if pred(c):
                return p.hand.pop(i)
        return None

    def lose_any_card(self, target, prefer_equip=False):
        if prefer_equip:
            for slot in ('weapon', 'armor', 'plus1', 'minus1'):
                if getattr(target, slot):
                    c = getattr(target, slot)
                    setattr(target, slot, None)
                    self.discard.append(c)
                    self.on_lose_equip(target, slot)
                    return c
        if target.hand:
            c = target.hand.pop(random.randrange(len(target.hand)))
            self.discard.append(c)
            if c[2] == '毒' and target.alive:
                self.lose_hp(target, 1)
            return c
        for slot in ('weapon', 'armor', 'plus1', 'minus1'):
            if getattr(target, slot):
                c = getattr(target, slot)
                setattr(target, slot, None)
                self.discard.append(c)
                self.on_lose_equip(target, slot)
                return c
        return None

    def on_lose_equip(self, p, slot):
        if p.id == 'wzry-044' and 'zuolun' not in p.once_round:
            p.once_round.add('zuolun')
            self.draw(p, 1)
        # 墨子【兼爱】：当你失去装备区里的武器牌后，你获得1点护盾（辅势力技）
        if p.id == 'wzry-072' and p.cur_faction == '辅' and slot == 'weapon':
            p.shield += 1

    def move_equip(self, owner, slot, receiver):
        """将 owner 装备区的一张牌移动到 receiver 的同名装备区（替换时旧牌进弃牌堆）。"""
        c = getattr(owner, slot)
        setattr(owner, slot, None)
        self.on_lose_equip(owner, slot)
        old = getattr(receiver, slot)
        if old:
            self.discard.append(old)
            self.on_lose_equip(receiver, slot)
        setattr(receiver, slot, c)
        return c

    def mo_jianai(self, src, target, amt):
        """墨子【兼爱】AI：决定是否防止伤害并移动场上一张牌。返回 True 表示已防止并执行移动。"""
        enemies = set(self.enemies_of(src))
        allies = [o for o in self.allies_of(src, include_self=True) if o.alive]
        target_is_ally = target in allies
        # 对敌人的致命一击不防止
        if not target_is_ally and target.hp <= amt:
            return False
        slots = ('weapon', 'armor', 'plus1', 'minus1')
        # 方案A：移动敌人的装备给墨子或友方
        eq_sources = []
        if target in enemies:
            for slot in slots:
                if getattr(target, slot):
                    eq_sources.append((target, slot))
        for e in self.alive_players():
            if e in enemies and e is not target:
                for slot in slots:
                    if getattr(e, slot):
                        eq_sources.append((e, slot))
        eq_sources.sort(key=lambda x: (0 if x[0] is target else 1, 0 if x[1] in ('armor', 'weapon') else 1))
        for owner, slot in eq_sources:
            for r in [src] + [a for a in allies if a is not src]:
                if r is owner or not r.alive:
                    continue
                if getattr(r, slot) is None:
                    self.move_equip(owner, slot, r)
                    return True
        # 方案B：把墨子自己的装备移给友方（摸两张牌；失去武器还会获得1点护盾）
        if src.equip_count() >= 2 or (src.equip_count() >= 1 and (src.hp >= 3 or target_is_ally)):
            for slot in ('weapon', 'armor', 'plus1', 'minus1'):
                if not getattr(src, slot):
                    continue
                for a in allies:
                    if a is src or not a.alive:
                        continue
                    if getattr(a, slot) is None:
                        self.move_equip(src, slot, a)
                        self.draw(src, 2)
                        return True
        return False

    def discard_from_hand(self, p, c, out_of_discard=False):
        self.discard.append(c)
        if c[2] == '毒' and p.alive:
            self.lose_hp(p, 1)
        if p.id == 'wzry-005' and out_of_discard and p.marks['暗'] > 0:
            p.marks['暗'] -= 1
            p.marks['光'] += 1
        if p.id == 'wzry-002' and out_of_discard:
            self.milaidi_place_mech(p)

    def milaidi_place_mech(self, p):
        enemies = self.enemies_of(p)
        if not enemies:
            return
        t = min(enemies, key=lambda o: o.hp)
        if len(t.tokens['械_装备']) < 3:
            t.tokens['械_装备'].append(('S', 1, '械'))
        elif len(t.tokens['械_武将']) < 2:
            t.tokens['械_武将'].append(('S', 1, '械'))
        elif len(t.tokens['械_判定']) < 1:
            t.tokens['械_判定'].append(('S', 1, '械'))

    def record_card_use(self, p, c, converted=False):
        col = 'R' if is_red(c) else 'B'
        if p.state.get('in_own_turn') and p.state.get('in_play_phase'):
            p.state['play_card_count'] = p.state.get('play_card_count', 0) + 1
        if p.id == 'wzry-060':
            if (p.level == 1 and is_normal_trick(c[2])) or (p.level == 2 and card_cat(c[2]) != 'basic'):
                p.once_play.discard('guanchuan')
        if p.id == 'wzry-030' and len(p.tokens['音']) < 4:
            p.tokens['音'].append(c)
        if p.id == 'wzry-020' and c[1] > p.last_rank and p.charge < 3:
            p.charge += 1
        if p.id == 'wzry-008' and p.last_color and col != p.last_color and p.state.get('in_own_turn'):
            p.marks['落子'] += 1
            if p.mission == 'active' and p.marks['落子'] >= 10:
                p.mission = 'success'
                p.marks['落子'] = 0
                self.draw(p, 3)
            es = self.enemies_of(p)
            chained = [e for e in es if e.chained]
            if p.mission == 'success':
                if chained:
                    for e in chained:
                        e.chained = False
                        self.deal_damage(p, e, 1, 'trick')
                elif es and random.random() < 0.5:
                    es[0].chained = True
                else:
                    self.draw(p, 1)
            else:
                if chained and not p.flipped and random.random() < 0.35:
                    for e in chained:
                        self.deal_damage(p, e, 1, 'trick')
                    p.flipped = True
                elif p.hand:
                    self.draw(p, 1)
                    if p.hand:
                        self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
                else:
                    self.draw(p, 1)
        p.last_color = col
        p.last_rank = c[1]

        if p.tokens['弹']:
            bomb_suit, owner = p.tokens['弹'][0]
            if c[0] == bomb_suit and owner.alive:
                p.tokens['弹'].clear()
                self.deal_damage(owner, p, 1, 'skill')

        if not converted and p.state.get('baili_pending'):
            baili, bullet = p.state.pop('baili_pending')
            self.discard.append(bullet)
            if baili.alive:
                if bullet[0] == c[0]:
                    self.deal_damage(baili, p, 1, 'skill')
                    self.draw(baili, 1)
                if abs(bullet[1] - c[1]) <= 2:
                    baili.flipped = False
                    self.draw(baili, 2)

        for d in self.alive_players():
            if d.id == 'wzry-038' and d.state.get('zhulang_suit') == c[0]:
                if p.id not in d.once_round and p.team == d.team:
                    d.once_round.add(p.id)
                    self.draw(p, 1)

        # 嬴政【帝令】：主公技，其他法势力角色使用的普通锦囊牌进入弃牌堆前，可以置于“王者军械库”
        if p.id != 'wzry-070' and p.cur_faction == '法' and is_normal_trick(c[2]):
            yz = next((o for o in self.alive_players() if o.id == 'wzry-070' and o.role == '主公'), None)
            if yz is not None and len(self.armory) < self.armory_cap():
                try:
                    idx = len(self.discard) - 1 - self.discard[::-1].index(c)
                    self.discard.pop(idx)
                    self.armory.append(c)
                except ValueError:
                    pass

        # 张良【操纵】使命：目标角色使用或打出声明类别的牌时，张良摸一张；累计四张后获得〖言灵〗
        for zl in self.alive_players():
            if zl.id == 'wzry-074' and zl is not p and zl.mission == 'active':
                zct = zl.state.get('caozong_target')
                if zct is p and card_cat(c[2]) == zl.state.get('caozong_cat', 'basic'):
                    self.draw(zl, 1)
                    zl.state['caozong_draws'] = zl.state.get('caozong_draws', 0) + 1
                    if zl.state['caozong_draws'] >= 4:
                        zl.mission = 'success'
                        zl.state['yanling'] = True

    def try_nullify(self, user, target):
        cands = self.allies_of(target, include_self=True)
        if self.mode != 'team' and target.role == '主公':
            for o in self.alive_players():
                if o.role == '忠臣' and o not in cands:
                    cands.append(o)
        for o in cands:
            c = self.pop_card(o, lambda x: x[2] == '无懈可击')
            if c:
                self.discard.append(c)
                self.record_card_use(o, c)
                if self.mode != 'team' and target.role == '主公' and o is not target:
                    o.known_loyal = True
                return True
            if o.id == 'wzry-020' and 'dangqian' not in o.once_round:
                rc = self.pop_card(o, is_red)
                if rc:
                    o.once_round.add('dangqian')
                    self.discard.append(rc)
                    self.record_card_use(o, rc, converted=True)
                    if self.mode != 'team' and target.role == '主公' and o is not target:
                        o.known_loyal = True
                    return True
        return False

    def can_target(self, src, target, c_name, sole=True):
        if not target.alive or target.state.get('jingwei'):
            return False
        if target.id == 'wzry-041' and is_slash(c_name) and any(o.tokens['灵'] for o in self.alive_players()):
            return False
        if target.id == 'wzry-058' and target.flipped and sole and (is_slash(c_name) or is_normal_trick(c_name)):
            return False
        if target.id == 'wzry-002' and src is not target:
            if src.tokens['械_判定'] or src.tokens['械_武将'] or src.tokens['械_装备']:
                src.tokens['械_判定'].clear()
                src.tokens['械_武将'].clear()
                src.tokens['械_装备'].clear()
                target.mitigated += 1
                return False
        if target.id == 'wzry-017' and sole and 'jianying' not in target.once_round and target.tokens['镜像']:
            target.once_round.add('jianying')
            self.discard.append(target.tokens['镜像'].pop())
            target.mitigated += 1
            return False
        if target.id == 'wzry-041' and target.state.get('yao_yang', True) and is_normal_trick(c_name) and src.team != target.team:
            target.state['yao_yang'] = False
            target.mitigated += 1
            self.draw(target, 1)  # 2026-12-31 卡面：【鹿灵】阳取消并摸一张牌
            return False
        if src.team != target.team and (is_slash(c_name) or c_name in ('决斗', '南蛮入侵', '万箭齐发', '火攻')):
            for zh in self.allies_of(target, include_self=True):
                if zh.id == 'wzry-063' and (zh is target or self.dist(zh, target) <= 1):
                    lvl = zh.level
                    lim = 2 if lvl >= 2 else 1
                    used = zh.state.get('boyun_used', 0)
                    if used < lim:
                        zh.state['boyun_used'] = used + 1
                        j = self.judge(zh)
                        # 1级: 花色相同 (~25%), 2级: 颜色相同 (~50%)
                        matched = (is_red(j) == (c_name in ('火杀', '火攻'))) if lvl >= 2 else (j[0] == ('H' if c_name in ('火杀', '火攻') else 'S'))
                        # More accurate uniform probabilities reflecting random card suit/color in deck
                        if (lvl >= 2 and random.random() < 0.5) or (lvl < 2 and random.random() < 0.25):
                            zh.charge = min(3, zh.charge + 1)
                            target.mitigated += 1
                            return False
                        break
        if src.team != target.team and (is_slash(c_name) or is_normal_trick(c_name)):
            for g in self.allies_of(target, include_self=True):
                if g.id == 'wzry-012' and g.tokens['伞'] and g is not target and self.in_range(g, target):
                    umb = g.tokens['伞'].pop()
                    target.tokens['伞'].append(umb)
                    j = self.judge(target)
                    if j[0] == 'C' or umb[0] == 'C':
                        target.mitigated += 1
                        return False
                    break
        if target.id == 'wzry-037' and c_name == '杀' and src is not target:
            target.mitigated += 1
            return False
        if target.id == 'wzry-016' and target.tokens['傀'] and src.team != target.team and not target.state.get('misan_off'):
            if target.hp <= 2 or is_slash(c_name):
                target.state['misan_off'] = True
                target.hand.extend(target.tokens['傀'])
                target.tokens['傀'].clear()
                target.mitigated += 1
                return False
        return True

    def deal_damage(self, src, target, amt, kind='slash', elem='normal', card_name='杀'):
        if not target.alive or amt <= 0 or target.state.get('jingwei'):
            return 0
        # 孙权【坐断】：当有“旌”的角色对孙权造成伤害时，判定；若其有与判定牌花色相同的“旌”，防止此伤害
        if target.id == 'wzry-068' and src and src is not target and src.alive and src.tokens['旌']:
            j = self.judge(target)
            matching = [c for c in src.tokens['旌'] if c[0] == j[0]]
            if matching:
                target.mitigated += amt
                if target.state.get('sunquan_melee', False):
                    for c in matching:
                        if c in src.tokens['旌']:
                            src.tokens['旌'].remove(c)
                        target.hand.append(c)
                        target.cards_drawn += 1
                else:
                    c = matching[0]
                    src.tokens['旌'].remove(c)
                    self.discard.append(c)
                return 0
        if target.armor and target.armor[2] == '藤甲' and elem == 'fire' and not self.has_black_gua(target):
            amt += 1
        if target.id == 'wzry-019':
            for _ in range(amt):
                if src and src.alive and src.total_cards() > 0:
                    c = self.lose_any_card(src)
                    target.tokens['星削'].append(c if c else self.draw_one_raw())
                else:
                    target.tokens['星削'].append(self.draw_one_raw())
            target.mitigated += amt
            return 0
        if target.id == 'wzry-010' and not target.state.get('in_own_turn') and target.hp <= 2:
            for slot in ('weapon', 'armor', 'plus1', 'minus1'):
                if getattr(target, slot):
                    setattr(target, slot, None)
                    target.mitigated += amt
                    return 0
        if src and src.state.get('niumo_debuff'):
            nm = src.state.pop('niumo_debuff')
            amt -= 1
            if nm.alive and target is not nm:
                self.draw(nm, 2)
            if amt <= 0:
                target.mitigated += 1
                return 0
        for nm in self.allies_of(target, include_self=True):
            if nm.id == 'wzry-028' and 'qiangli' not in nm.once_round and target.hp <= nm.hp:
                cat = card_cat(card_name)
                dc = self.pop_card(nm, lambda x: card_cat(x[2]) == cat)
                if dc:
                    nm.once_round.add('qiangli')
                    self.discard_from_hand(nm, dc, out_of_discard=True)
                    amt -= 1
                    target.mitigated += 1
                    if amt <= 0:
                        return 0
                    break
        if target.id == 'wzry-027' and target.charge > 0:
            spend = min(target.charge, amt)
            target.charge -= spend
            amt -= spend
            target.mitigated += spend
            if amt <= 0:
                es = [e for e in self.enemies_of(target) if self.dist(target, e) <= 1]
                if es:
                    self.resolve_slash(target, es[0], ('S', 7, '杀'), counted=False)
                return 0
        if target.tokens['灵']:
            spend = min(len(target.tokens['灵']), amt)
            for _ in range(spend):
                self.discard.append(target.tokens['灵'].pop())
            amt -= spend
            target.mitigated += spend
            if amt <= 0:
                return 0
        if target.id == 'wzry-049' and target.state.get('bawang_active') and target.hp - amt <= 0:
            target.mitigated += amt
            return 0
        if target.shield > 0:
            absorb = min(target.shield, amt)
            target.shield -= absorb
            amt -= absorb
            target.mitigated += absorb
            if target.id == 'wzry-065' and target.shield == 0 and src and src.alive and src is not target and src.team != target.team:
                # 2026-12-31 卡面：破盾后可以弃置一张牌，视为对伤害来源使用【乐不思蜀】
                pay = None
                if target.hand:
                    pay = target.hand.pop(self.pick_discard_idx(target))
                    self.discard_from_hand(target, pay)
                elif target.equip_count():
                    pay = self.lose_any_card(target, prefer_equip=True)
                if pay is not None and not any(dn == '乐不思蜀' for _, dn in src.delays):
                    src.delays.append((('S', 6, '乐不思蜀'), '乐不思蜀'))
            if amt <= 0:
                return 0

        # 墨子【兼爱】：辅势力技，当你对其他角色造成伤害时，可以防止此伤害并移动场上的一张牌
        if (src and src.alive and src.id == 'wzry-072' and src.cur_faction == '辅'
                and target is not src and target.alive):
            if self.mo_jianai(src, target, amt):
                target.mitigated += amt
                return 0

        target.hp -= amt
        target.dmg_taken += amt
        if src and src.alive:
            src.dmg_dealt += amt
            if src.id == 'wzry-072':
                src.state['mo_damage_turn'] = True
            if self.mode != 'team' and target.role == '主公' and src is not target:
                src.known_rebel = True

        if src and src.alive:
            if src.id == 'wzry-003': src.marks['风'] = min(2, src.marks['风'] + 1)
            if src.id == 'wzry-005':
                mv = min(src.marks['光'], amt)
                src.marks['光'] -= mv
                src.marks['暗'] += mv
            if src.id == 'wzry-006': src.charge = min(3, src.charge + amt)
            if src.id == 'wzry-019' and src.tokens['星削']: src.tokens['星削'].pop()
            if src.id == 'wzry-034' and src is not target:
                if target.marks['印'] == 0:
                    target.marks['印'] = 1
                elif self.dist(src, target) <= 1 and src.hp < src.max_hp:
                    target.marks['印'] = 0
                    src.hp = min(src.max_hp, src.hp + 1)
            if src.id == 'wzry-053': src.marks['宫本伤'] += amt
            if src.id == 'wzry-057' and src.cur_faction == '战':
                self.draw(src, amt); src.cur_faction = '刺'
            elif src.id == 'wzry-057' and src.cur_faction == '刺' and 'liuying' not in src.once_turn:
                src.once_turn.add('liuying'); self.draw(src, 2); src.cur_faction = '战'
            if src.id == 'wzry-056' and src.fu_sang:
                src.state['fs_dmg'] = True

        if target.id == 'wzry-003': target.marks['风'] = min(2, target.marks['风'] + 1)
        if target.id == 'wzry-063' and kind in ('slash', 'trick') and target.level < 2: target.level = 2
        if target.id == 'wzry-048': target.charge = min(4, target.charge + 1)
        if src and src.id == 'wzry-048': src.charge = min(4, src.charge + 1)
        if target.id == 'wzry-057' and target.cur_faction == '战' and target.alive:
            self.draw(target, amt); target.cur_faction = '刺'
        if target.tokens['塔'] and src and src.alive and len(target.hand) >= 3:
            self.discard_from_hand(target, target.hand.pop(0), out_of_discard=True)
            if target.hand:
                self.discard_from_hand(target, target.hand.pop(0), out_of_discard=True)
            self.lose_hp(src, 1)
        for sb in self.allies_of(target, include_self=True):
            if sb.id == 'wzry-043' and 'shibo' not in sb.once_round and sb.hand and target.alive:
                sb.once_round.add('shibo')
                target.tokens['时波'].append(sb.hand.pop(0))
                break
        for my in self.alive_players():
            if my.id == 'wzry-006' and my is not src and my is not target and not my.state.get('in_own_turn') and target.team != my.team and target.alive:
                sc = self.pop_card(my, lambda x: is_slash(x[2]))
                if sc:
                    self.resolve_slash(my, target, sc, counted=False)
                    break

        if src and src.alive and src.id == 'wzry-062' and target is not src and self.dist(src, target) <= 1 and src.tokens['噬']:
            if src.hp < src.max_hp:
                src.hand.append(src.tokens['噬'].pop()); src.cards_drawn += 1
                src.hp = min(src.max_hp, src.hp + 1)
        # 孙权【坐断】：对一名其他角色造成伤害后，将牌堆顶一张牌正面向上置于其武将牌上，称为“旌”
        # 2027-01-01 调整：先摸一张牌，再将一张牌（手牌）正面向上置于其武将牌上
        if src and src.alive and src.id == 'wzry-068' and target is not src and amt > 0:
            self.draw(src, 1)
            if target.hp > 0 and src.hand:
                c_zj = src.hand.pop(self.pick_discard_idx(src))
                target.tokens['旌'].append(c_zj)
        if target.tokens['噬']:
            shi_cnt = len(target.tokens['噬'])
            self.discard.extend(target.tokens['噬']); target.tokens['噬'].clear()
            for dh in self.alive_players():
                if dh.id == 'wzry-062' and dh is not target:
                    self.lose_hp(dh, amt)
                    if dh.alive and shi_cnt > amt:
                        self.draw(dh, shi_cnt - amt)
                    break
        # 明世隐【临卦】红色“卦”：当其造成伤害后，其可以获得此“卦”并摸一张牌
        if src and src.alive and src is not target and src.tokens['卦']:
            for rc in [c for c in src.tokens['卦'] if is_red(c)]:
                src.tokens['卦'].remove(rc)
                src.hand.append(rc)
                self.draw(src, 1)
        # 明世隐【临卦】黑色“卦”：当其受到伤害后，明世隐可以获得此“卦”及其一张牌
        if target.tokens['卦'] and target is not src:
            blacks = [c for c in target.tokens['卦'] if is_black(c)]
            if blacks:
                ming = next((o for o in self.alive_players() if o.id == 'wzry-071' and o is not target), None)
                if ming is not None:
                    for bc in blacks:
                        target.tokens['卦'].remove(bc)
                        ming.hand.append(bc)
                    if target.total_cards() > 0:
                        got = self.lose_any_card(target)
                        if got:
                            ming.hand.append(got)
        if target.hp <= 0:
            self.handle_dying(target, src)

        # 刘邦【汉兴】：主公技，当你受到伤害后，其他辅势力角色可以各交给你一张牌
        if target.id == 'wzry-069' and target.alive and target.role == '主公' and amt > 0:
            for hy in self.allies_of(target, include_self=True):
                if hy is not target and hy.cur_faction == '辅' and hy.hand:
                    c = hy.hand.pop(self.pick_discard_idx(hy))
                    target.hand.append(c)

        if elem in ('fire', 'thunder') and target.chained:
            target.chained = False
            for o in self.alive_players():
                if o is not target and o.chained:
                    o.chained = False
                    self.deal_damage(src, o, amt, 'chain', elem=elem)
        return amt

    def lose_hp(self, p, amt):
        if not p.alive or amt <= 0:
            return
        p.hp -= amt
        p.dmg_taken += amt
        if p.hp <= 0:
            self.handle_dying(p, None)

    def handle_dying(self, p, killer):
        if not p.alive:
            return
        if p.id == 'wzry-008' and p.mission == 'active':
            p.mission = 'fail'; p.marks['落子'] = 0; p.hp = 1; self.draw(p, 2); return
        if p.id == 'wzry-029' and p.mission == 'active':
            p.mission = 'fail'; p.hp = 1; return
        if p.id == 'wzry-034' and 'huisu' not in p.limited_used:
            p.limited_used.add('huisu')
            seals = sum(o.marks['印'] for o in self.alive_players())
            for o in self.alive_players(): o.marks['印'] = 0
            p.hp = min(p.max_hp, 1 + seals); self.draw(p, seals); return
        if p.id == 'wzry-051' and 'zhengyi' not in p.limited_used:
            p.limited_used.add('zhengyi'); p.hp = 1; p.marks['热'] = 3; return
        if p.id == 'wzry-060' and p.mission == 'active':
            p.mission = 'fail'; p.hp = 1; p.flipped = True; p.state['jingwei'] = True; return
        if p.id == 'wzry-074' and p.mission == 'active':
            # 张良【操纵】失败：回复1点体力，然后加1点体力上限（若仍未脱离濒死则继续求桃）
            p.mission = 'fail'
            p.hp += 1
            p.max_hp += 1
            if p.hp > 0:
                return
        # 明世隐【泰卦】：当有红色“卦”的角色进入濒死状态时，可以翻面并平衡体力，然后将所有“卦”置入弃牌堆
        if p.hp <= 0 and self.has_red_gua(p):
            ming = next((o for o in self.alive_players() if o.id == 'wzry-071' and o is not p), None)
            if ming is not None and p in self.allies_of(ming, include_self=True):
                new_hp = math.ceil((ming.hp + p.hp) / 2)
                if new_hp >= 1:
                    ming.flipped = not ming.flipped
                    ming.hp = new_hp
                    p.hp = new_hp
                    for o in self.alive_players():
                        if o.tokens['卦']:
                            self.discard.extend(o.tokens['卦']); o.tokens['卦'].clear()
                    if p.hp > 0:
                        return

        while p.hp <= 0:
            saved = False
            wc = self.pop_card(p, lambda x: x[2] == '酒')
            if wc:
                self.discard.append(wc); p.hp += 1; continue
            saviors = self.allies_of(p, include_self=True)
            if self.mode != 'team' and p.role == '主公':
                for o in self.alive_players():
                    if o.role == '忠臣' and o not in saviors:
                        saviors.append(o)
            for o in saviors:
                if o.marks['忘忧'] > 0:
                    o.marks['忘忧'] -= 1; p.hp += 1; saved = True
                    if self.mode != 'team' and p.role == '主公' and o is not p:
                        o.known_loyal = True
                    break
                tc = self.pop_card(o, lambda x: x[2] == '桃')
                if tc:
                    self.discard.append(tc); p.hp += 1; saved = True
                    if self.mode != 'team' and p.role == '主公' and o is not p:
                        o.known_loyal = True
                    break
            if not saved and p.id == 'wzry-061' and 'tianxiang_dying' not in p.once_turn and p.hand:
                p.once_turn.add('tianxiang_dying')
                # Put all hand cards on top of deck, treat as 桃 (龙鸣: if hp==1 before heal, +1)
                heal_amt = 2 if p.hp == 1 else 1
                for c in reversed(p.hand):
                    self.deck.append(c)
                p.hand.clear()
                p.hp = min(p.max_hp, p.hp + heal_amt)
                saved = True
            if not saved:
                break

        if p.hp <= 0:
            if p.id == 'wzry-065':
                es = self.enemies_of(p)
                if es:
                    tgt = max(es, key=lambda o: (get_threat(o.id), o.hp))
                    tgt.marks['凛冬'] += 1
            zk_targets = [o for o in self.alive_players() if o is not p and self.dist(p, o) <= 1] if p.id == 'wzry-059' else []
            p.alive = False
            p.dead_round = self.round_num
            # 死亡时清理武将牌上的牌（韩信“枪”、明世隐“卦”）
            if p.tokens['枪']:
                self.discard.extend(p.tokens['枪']); p.tokens['枪'].clear()
            if p.tokens['卦']:
                self.discard.extend(p.tokens['卦']); p.tokens['卦'].clear()
            if p.id == 'wzry-071':
                for o in self.alive_players():
                    if o.tokens['卦']:
                        self.discard.extend(o.tokens['卦']); o.tokens['卦'].clear()
            # 张良【操纵】成功：所选角色死亡时获得〖言灵〗
            for zl in self.alive_players():
                if zl.id == 'wzry-074' and zl.mission == 'active' and zl.state.get('caozong_target') is p:
                    zl.mission = 'success'
                    zl.state['yanling'] = True
            if killer and killer.alive:
                killer.kills += 1
                if killer.id == 'wzry-019' and killer.tokens['星削']:
                    killer.hand.extend(killer.tokens['星削'])
                    killer.tokens['星削'].clear()
                if self.mode != 'team':
                    if p.role == '反贼':
                        self.draw(killer, 3)
                    elif p.role == '忠臣' and killer.role == '主公':
                        self.discard.extend(killer.hand)
                        killer.hand.clear()
                        for slot in ('weapon', 'armor', 'plus1', 'minus1'):
                            c = getattr(killer, slot)
                            if c:
                                self.discard.append(c)
                                setattr(killer, slot, None)
            if any(p.tokens[k] for k in ('械_判定', '械_武将', '械_装备')):
                for m in self.alive_players():
                    if m.id == 'wzry-002':
                        for _ in range(3): self.milaidi_place_mech(m)
            if p.id == 'wzry-042':
                # Issue #1 审阅：恶德只替换“死亡时牌堆里”的至多三张【桃】，之后摸到或从弃牌堆
                # 洗回的【桃】不再变化（不再使用永久 poison_mode）。
                peach_idxs = [i for i, c in enumerate(self.deck) if c[2] == '桃']
                for i in random.sample(peach_idxs, min(3, len(peach_idxs))):
                    suit, rank, _ = self.deck[i]
                    self.deck[i] = (suit, rank, '毒')
            if zk_targets:
                for o in zk_targets:
                    self.deal_damage(p, o, 1, 'skill')
            self.check_win()

    def ask_dodge(self, target):
        if (target.armor and len(target.tokens['噬']) < 2 and target.armor[2] == '八卦'
                and not self.has_black_gua(target)):
            j = self.judge(target)
            if is_red(j):
                return True
        # 韩信【夺命】：打出一张“枪”中的【闪】；若为他人回合且当前回合角色为敌人，可视为对其使用【杀】
        if target.id == 'wzry-073' and self.hanxin_can_duming(target):
            cur_t = self.cur_turn_player
            hx_dodge = any(c[2] == '闪' for c in target.tokens['枪'])
            hx_trigger = (cur_t is not None and cur_t is not target and cur_t.alive
                          and cur_t.team != target.team and self.slash_in_range(target, cur_t))
            if hx_dodge and hx_trigger and not target.state.get('in_own_turn'):
                self.hanxin_play_qiang_dodge(target)
                return True
        c = self.pop_card(target, lambda x: x[2] == '闪')
        if c:
            self.discard.append(c)
            self.record_card_use(target, c)
            return True
        if target.id == 'wzry-073' and self.hanxin_can_duming(target) and any(c[2] == '闪' for c in target.tokens['枪']):
            if self.hanxin_play_qiang_dodge(target):
                return True
        # 明世隐可以将黑色“卦”当【闪】使用或打出
        if target.id == 'wzry-071' and self.ming_use_gua_as_dodge(target):
            return True
        if target.id == 'wzry-061' and 'tianxiang_dodge' not in target.once_turn and 1 <= len(target.hand) <= 2:
            target.once_turn.add('tianxiang_dodge')
            for hc in reversed(target.hand):
                self.deck.append(hc)
            target.hand.clear()
            if target.hp <= 4 and self.cur_turn_player and self.cur_turn_player.alive and self.cur_turn_player is not target and self.cur_turn_player.hand:
                target.tokens['龙鸣'].append(self.cur_turn_player.hand.pop(0))
            return True
        return False

    def resolve_slash(self, src, target, card, counted=True, dmg_bonus=0, unblockable=False, elem=None, ignore_armor=False):
        if not src.alive or not target.alive:
            return False
        if not self.can_target(src, target, card[2], sole=True):
            return False
        if counted:
            src.used_slash += 1
        # 刘备【强化】：使用【杀】指定目标后，可弃置至多三张【杀】，换取不能响应/加伤
        if src.id == 'wzry-067':
            d67 = self.dist(src, target)
            extra = sum(1 for c in src.hand if is_slash(c[2]))
            n67 = 0
            if d67 == 3:
                n67 = 3 if extra >= 3 else 0
            elif d67 == 2:
                n67 = 3 if extra >= 3 else (2 if extra >= 2 else 0)
            elif d67 == 1:
                n67 = 3 if extra >= 3 else (2 if extra >= 2 else (1 if extra >= 1 else 0))
            if n67 > 0:
                for _ in range(n67):
                    sc67 = self.pop_card(src, lambda x: is_slash(x[2]))
                    if sc67:
                        self.discard_from_hand(src, sc67, out_of_discard=True)
                src.state['qianghua_used_turn'] = True
                if n67 == d67 or n67 == 3:
                    unblockable = True
                if n67 > d67:
                    dmg_bonus += 1
            src.state['qianghua_draw'] = n67
        if src.id == 'wzry-052':
            if src.state.get('in_own_turn') and 'siwen_draw' not in src.once_turn:
                src.once_turn.add('siwen_draw')
                need = src.max_hp - len(src.hand)
                if need > 0: self.draw(src, need)
            elif not src.state.get('in_own_turn'):
                dmg_bonus += 1
        if src.id == 'wzry-051':
            if src.marks['热'] > 0 and src.hp < src.max_hp:
                src.marks['热'] -= 1; src.hp = min(src.max_hp, src.hp + 1)
            elif src.state.get('in_own_turn') and 'shesheng' not in src.once_play and src.hp >= 2:
                src.once_play.add('shesheng'); self.lose_hp(src, 1); dmg_bonus += 1
        if target.id == 'wzry-051' and target.marks['热'] > 0 and target.hp < target.max_hp:
            target.marks['热'] -= 1; target.hp = min(target.max_hp, target.hp + 1)
        if src.id == 'wzry-047' and target.tokens['塔']:
            src.hand.append(target.tokens['塔'].pop())
            src.hp = min(src.max_hp, src.hp + 1)
        if src.id == 'wzry-054' and target.marks['鹰'] > 0:
            target.marks['鹰'] = 0
            if target.hand:
                c = target.hand.pop(0); src.hand.append(c)
                if card_cat(c[2]) == 'basic': unblockable = True
                else: dmg_bonus += 1
            else:
                src.flipped = True; unblockable = True; dmg_bonus += 1
        if src.id == 'wzry-036' and 'huoli' not in src.once_turn and len(src.hand) >= 2:
            tc = self.pop_card(src, lambda x: card_cat(x[2]) == 'trick')
            if tc:
                src.once_turn.add('huoli')
                self.discard_from_hand(src, tc, out_of_discard=True)
                dmg_bonus += 1
        if src.id == 'wzry-045' and src.state.get('in_own_turn') and 'sheji' not in src.once_play:
            src.once_play.add('sheji')
            x = src.attack_range()
            # 2026-12-31 卡面：【射击】观看牌堆顶的 1+X 张牌（X 为攻击范围）
            peek = [self.draw_one_raw() for _ in range(min(1 + x, 7))]
            bi = next((i for i, c in enumerate(peek) if card_cat(c[2]) == 'basic'), None)
            if bi is not None:
                src.hand.append(peek.pop(bi))
                src.cards_drawn += 1
            peek.sort(key=lambda c: c[1], reverse=True)
            top, bot = peek[:2], peek[2:]
            self.discard.extend(bot)
            for c in reversed(top): self.deck.append(c)
        if src.id == 'wzry-018':
            self.draw(src, 1)
            if not target.tokens['砂'] and src.hand:
                target.tokens['砂'].append(src.hand.pop(0))
        if src.id == 'wzry-035':
            if src.state.get('ao_cur') == '风' and target.total_cards() > 0:
                self.lose_any_card(target)
            if src.state.get('ao_skill') == '司雨':
                self.draw(src, 1)
        if src.id == 'wzry-010' and not src.weapon:
            if target.hand:
                self.discard_from_hand(target, target.hand.pop(0), out_of_discard=True)
            else:
                self.draw(src, 1)
        zh_ignore_armor = ignore_armor
        if src.id == 'wzry-063' and src.charge > 0:
            spend = 3 if src.charge >= 3 else (2 if src.charge >= 2 else 1)
            src.charge -= spend
            if spend >= 1 and target.hand:
                self.discard_from_hand(target, target.hand.pop(0), out_of_discard=True)
            if spend >= 2:
                zh_ignore_armor = True
                self.draw(src, 1)
            if spend >= 3:
                dmg_bonus += 1
        if (not zh_ignore_armor and target.armor and len(target.tokens['噬']) < 2 and target.armor[2] == '仁王'
                and is_black(card) and card[2] == '杀' and not self.has_black_gua(target)):
            target.mitigated += 1
            if src.id == 'wzry-067':
                self.draw(src, src.state.pop('qianghua_draw', 0))
            return False
        if (not zh_ignore_armor and target.armor and len(target.tokens['噬']) < 2 and target.armor[2] == '藤甲'
                and card[2] == '杀' and not self.has_black_gua(target)):
            target.mitigated += 1
            if src.id == 'wzry-067':
                self.draw(src, src.state.pop('qianghua_draw', 0))
            return False

        # 刘邦【御战】：每轮限一次，当一名其他角色成为【杀】的目标后，移去自己任意点护盾给其护盾并摸等量牌
        if target.id != 'wzry-069':
            lq69 = next((o for o in self.allies_of(target, include_self=True)
                         if o.id == 'wzry-069' and o is not target and o.shield > 0
                         and 'yuzhan' not in o.once_round), None)
            if lq69 is not None:
                x69 = lq69.shield
                lq69.shield = 0
                target.shield += x69
                lq69.once_round.add('yuzhan')
                target.state['yuzhan_lq'] = lq69
        # 嬴政【王权·剑为盾】：成为【杀】目标后，可将一张【杀】置于军械库并获得1点护盾（己方角色才发动）
        yz_fu = next((o for o in self.alive_players() if o.id == 'wzry-070'), None)
        if (self.yingzheng_decree() == 'shield' and yz_fu is not None
                and (target is yz_fu or target in self.allies_of(yz_fu, include_self=True))
                and len(self.armory) < self.armory_cap()):
            sc_fu = self.pop_card(target, lambda x: is_slash(x[2]))
            if sc_fu:
                self.armory.append(sc_fu)
                target.shield += 1

        dodged = False if unblockable else self.ask_dodge(target)
        src.state['last_slash_dodged'] = dodged
        if dodged and src.id == 'wzry-033' and card[2] == '杀' and src.state.get('xinyue_active'):
            src.state['xinyue_lost'] = True

        dealt = 0
        if not dodged:
            dmg = 1 + dmg_bonus + (1 if src.drunk else 0)
            # 曹操【霸道·背水】：防止此伤害，获得等同于此伤害值的“浴”标记
            if src.id == 'wzry-066' and src.state.get('in_play_phase') and src.state.get('badao_used', 0) < 3 and target.hp > dmg and target.alive:
                # 仅当这次背水能直接凑满觉醒，或已攒到 3 枚以上（下一击即醒）时才值得放弃伤害
                want_beishui = (not src.awakened and src.marks['浴'] < 5
                                and (src.marks['浴'] + dmg >= 5 or src.marks['浴'] >= 3))
                if want_beishui:
                    src.marks['浴'] += dmg + 1   # 2027-01-01 调整：获得 X+1 枚“浴”
                    src.state['badao_used'] = src.state.get('badao_used', 0) + 1
                    src.drunk = False
                    target.mitigated += dmg
                    return False
            src.drunk = False
            el = elem or ('fire' if card[2] == '火杀' else 'thunder' if card[2] == '雷杀' else 'normal')
            dealt = self.deal_damage(src, target, dmg, 'slash', elem=el, card_name=card[2])
            if dealt > 0:
                if src.id == 'wzry-060':
                    self.draw(src, 1); src.marks['athena_hit'] += 1
                if src.id == 'wzry-045': src.marks['日'] += 1
                if src.id == 'wzry-035' and src.state.get('ao_cur') == '水' and src.hp < src.max_hp:
                    src.hp += 1
                if src.id == 'wzry-035' and src.state.get('ao_skill') == '掌火':
                    src.state['ao_fire_targets'].add(target)
                if src.id == 'wzry-055': src.charge = min(4, src.charge + 1)
                if src.id == 'wzry-036' and src.state.get('huopao_slash'):
                    for _ in range(3):
                        c = self.draw_one_raw()
                        if card_cat(c[2]) == 'basic' and not is_slash(c[2]):
                            src.hand.append(c); src.cards_drawn += 1
                        else:
                            self.discard.append(c)
                if src.id == 'wzry-037' and not src.state.get('shushen_chain') and target.alive:
                    j = self.judge(src)
                    if j[0] == 'C':
                        src.state['shushen_chain'] = True
                        self.resolve_slash(src, target, ('C', 7, '杀'), counted=False)
                        src.state['shushen_chain'] = False
                    else:
                        src.hand.append(j); src.cards_drawn += 1
                if src.id == 'wzry-053' and src.awakened:
                    cnt = (src.max_hp - src.hp) + 2
                    for _ in range(cnt):
                        c = self.draw_one_raw()
                        if card_cat(c[2]) == 'equip':
                            self.discard.append(c)
                            if src.hp < src.max_hp: src.hp += 1
                        else:
                            src.hand.append(c); src.cards_drawn += 1
            # 曹操【霸道】选项①/②
            if dealt > 0 and src.id == 'wzry-066' and src.state.get('in_play_phase') and src.state.get('badao_used', 0) < 3:
                src.state['badao_used'] = src.state.get('badao_used', 0) + 1
                if counted and (any(is_slash(c[2]) for c in src.hand) or (src.weapon and src.weapon[2] == '连弩')):
                    src.used_slash = max(0, src.used_slash - 1)   # 此【杀】不计入使用次数
                else:
                    self.draw(src, 1)
                    if target.total_cards() > 0:
                        if target.hand:
                            tc = target.hand.pop(self.pick_discard_idx(target))
                            self.discard_from_hand(target, tc, out_of_discard=True)
                        else:
                            self.lose_any_card(target, prefer_equip=True)
            # 曹操【魏武】：主公技，其他战势力角色使用的牌造成伤害后，可令曹操获得之（按【杀】实现）
            if dealt > 0 and src.id != 'wzry-066' and src.cur_faction == '战' and target is not src:
                cc = next((o for o in self.alive_players() if o.id == 'wzry-066' and o.role == '主公'), None)
                if (cc is not None and cc.alive and cc.state.get('weiwu_turn', -1) != self.turn_seq
                        and cc in self.allies_of(src, include_self=True)):
                    try:
                        idxw = len(self.discard) - 1 - self.discard[::-1].index(card)
                        self.discard.pop(idxw)
                        cc.hand.append(card)
                        cc.state['weiwu_turn'] = self.turn_seq
                    except ValueError:
                        pass
        else:
            src.drunk = False
            if src.id == 'wzry-003' and src.state.get('zhanfang_card'):
                src.hand.append(src.state.pop('zhanfang_card'))
            if src.id == 'wzry-053' and src.awakened:
                src.state['next_unblockable'] = True

        # 刘邦【御战】后续：此牌结算结束后，若目标仍有护盾，可移去其所有护盾，对与其距离1以内的另一名角色造成1点伤害
        lq_pending = target.state.pop('yuzhan_lq', None)
        if lq_pending is not None and lq_pending.alive and target.alive and target.shield > 0:
            target.shield = 0
            cands_yz = [e for e in self.enemies_of(lq_pending)
                        if e.alive and e is not target and self.dist(target, e) <= 1]
            if cands_yz:
                tgt_yz = min(cands_yz, key=lambda o: (o.hp, -get_threat(o.id)))
                self.deal_damage(lq_pending, tgt_yz, 1, 'skill')

        for gb in self.alive_players():
            if gb.id == 'wzry-053' and gb is not src and gb is not target and 'kongming' not in gb.once_turn and self.slash_in_range(gb, src) and src.team != gb.team:
                sc = self.pop_card(gb, lambda x: is_slash(x[2]))
                if sc:
                    gb.once_turn.add('kongming')
                    self.resolve_slash(gb, src, sc, counted=False)
                    break
        # 刘备【强化】2027-01-01 调整：此【杀】结算结束后，摸 X 张牌（X 为指定目标时以此法弃置的【杀】总数）
        if src.id == 'wzry-067':
            self.draw(src, src.state.pop('qianghua_draw', 0))
        return dealt > 0

    def run_turn(self, p):
        if not p.alive or self.check_win():
            return
        self.cur_turn_player = p
        self.turn_seq += 1
        p.turns += 1
        p.used_slash = 0
        p.extra_slash = 0
        p.drunk = False
        p.last_color = None
        p.last_rank = 0
        p.once_turn.clear()
        for _o in self.alive_players(): _o.state['boyun_used'] = 0
        p.once_play.clear()
        p.state['in_own_turn'] = True
        p.state['fs_dmg'] = False
        p.state['xinyue_lost'] = False
        p.state['ao_fire_targets'] = set()
        p.state['daqiao_range_from'] = None
        p.state['misan_off'] = False
        p.state['yao_yang'] = True
        p.state['beishui_nodist'] = False
        p.state['mo_damage_turn'] = False
        p.state['zl_targets'] = set()
        if p.id == 'wzry-067':
            p.state['qianghua_used_turn'] = False
        if p.id == 'wzry-003': p.marks['风'] = 0
        if p.id == 'wzry-041':
            for o in self.alive_players(): o.tokens['灵'].clear()
        if p.id == 'wzry-046':
            for o in self.alive_players():
                if o.tokens['潮']:
                    p.hand.extend(o.tokens['潮'])
                    o.tokens['潮'].clear()

        if p.seat == 0:
            for o in self.alive_players():
                o.once_round.clear()
                if o.id == 'wzry-038':
                    o.state['zhulang_suit'] = SUITS[self.round_num % 4]
                if o.id == 'wzry-065':
                    if o.shield == 0:
                        o.shield += 1
                    else:
                        self.draw(o, 1)

        if p.id == 'wzry-061' and p.tokens['龙鸣']:
            p.hand.extend(p.tokens['龙鸣']); p.tokens['龙鸣'].clear()
        if p.id == 'wzry-062':
            for o in self.alive_players():
                if o is not p and o.tokens['噬']:
                    self.discard.extend(o.tokens['噬']); o.tokens['噬'].clear()
        if p.id == 'wzry-060' and p.state.get('jingwei'):
            p.state['jingwei'] = False; p.hp = p.max_hp; self.draw(p, 3)
        if p.id == 'wzry-053' and not p.awakened and p.marks['宫本伤'] >= 6:
            p.awakened = True; self.draw(p, 3)
            ec = p.equip_count(); p.weapon = p.armor = p.plus1 = p.minus1 = None
            p.hp = min(p.max_hp, p.hp + ec)
        if p.id == 'wzry-018' and not p.awakened:
            if all(o.tokens['砂'] for o in self.alive_players() if o is not p):
                p.awakened = True; p.max_hp += 1; p.hp += 1
        if p.id == 'wzry-016' and p.tokens['傀']:
            p.hand.extend(p.tokens['傀']); p.tokens['傀'].clear()
        if p.id == 'wzry-039' and 'wangyou' not in p.limited_used and any(o.hp < o.max_hp for o in self.allies_of(p, include_self=True)):
            p.limited_used.add('wangyou')
            for o in self.allies_of(p, include_self=True)[:1 + p.equip_count()]:
                if o.hp < o.max_hp: o.hp += 1
                o.marks['忘忧'] += 1

        for o in self.alive_players():
            if o.id == 'wzry-006' and o.charge >= 3:
                o.charge -= 3; self.draw(o, 3)
            if o.id == 'wzry-038' and o is not p and o.team == p.team and 'tianlai' not in o.limited_used:
                o.limited_used.add('tianlai')
                if len(p.hand) < p.max_hp:
                    self.draw(p, max(0, p.max_hp - len(p.hand)))
                elif p.charge < 3 and p.id in ('wzry-006', 'wzry-020', 'wzry-027', 'wzry-048', 'wzry-055'):
                    p.charge = 3
            if o.id == 'wzry-041' and o is not p and any(x.tokens['灵'] for x in self.alive_players()):
                alive_now = self.alive_players()
                # Check if current turn player is the last player before Yao's turn
                if p in alive_now and o in alive_now:
                    dist_to_yao = (alive_now.index(o) - alive_now.index(p)) % len(alive_now)
                else:
                    dist_to_yao = 1
                # Pop ONLY right before Yao's turn (free cards before expiration!) OR when hand is empty and safe
                if dist_to_yao == 1 or (len(o.hand) == 0 and o.hp >= 2):
                    cnt = sum(len(x.tokens['灵']) for x in alive_now)
                    for x in alive_now:
                        self.discard.extend(x.tokens['灵']); x.tokens['灵'].clear()
                    self.draw(o, cnt)
            if o.id == 'wzry-007' and 'mengdie' not in o.once_round and o.hand and o.team == p.team:
                o.once_round.add('mengdie')
                self.discard_from_hand(o, o.hand.pop(0), out_of_discard=True)
                p.shield += 1

        # ===== 2027-01-01 新武将：回合开始/准备阶段 =====
        if p.id == 'wzry-066' and not p.awakened and p.marks['浴'] >= 5:
            # 曹操【浴血】觉醒：移去所有“浴”，对一名其他角色进行 X 次判定，判出【杀】则造成1点伤害并回复1点体力
            x_yx = p.marks['浴']; p.marks['浴'] = 0
            self.draw(p, 2)   # 2027-01-01 调整：觉醒时摸两张牌
            others_yx = [o for o in self.alive_players() if o is not p]
            if others_yx:
                tgt_yx = min(others_yx, key=lambda o: (0 if o.team != p.team else 1, o.hp))
                for _ in range(x_yx):
                    j_yx = self.judge(p)
                    if is_slash(j_yx[2]):
                        if tgt_yx.alive:
                            self.deal_damage(p, tgt_yx, 1, 'skill')
                        if p.alive and p.hp < p.max_hp:
                            p.hp = min(p.max_hp, p.hp + 1)
            p.awakened = True
        if p.id == 'wzry-068' and not p.awakened and sum(len(o.tokens['旌']) for o in self.alive_players()) >= 5:
            # 孙权【麾旌】觉醒：+1体力上限，回复至上限并将手牌补至上限，切换至近战形态
            p.awakened = True
            p.max_hp += 1
            p.hp = p.max_hp
            if len(p.hand) < p.max_hp:
                self.draw(p, p.max_hp - len(p.hand))
            p.state['sunquan_melee'] = True
        if p.id == 'wzry-067' and 'yide' not in p.limited_used:
            # 刘备【以德】限定技：准备阶段弃置所有【杀】与判定区牌，摸等量牌并获得等量护盾
            xs67 = sum(1 for c in p.hand if c[2] == '杀')
            if xs67 > 0:
                p.limited_used.add('yide')
                for _ in range(xs67):
                    sc67 = self.pop_card(p, lambda x: x[2] == '杀')
                    if sc67:
                        self.discard_from_hand(p, sc67, out_of_discard=True)
                if p.delays:
                    self.discard.extend(dc for dc, _ in p.delays)
                    p.delays.clear()
                self.draw(p, xs67)
                p.shield += xs67
        if p.id == 'wzry-069' and p.shield >= 1:
            # 刘邦【霸业】准备阶段：移去所有护盾，对距离1以内一名其他角色造成1点伤害并摸等量牌
            es69 = [e for e in self.enemies_of(p) if self.dist(p, e) <= 1]
            if es69:
                x69 = p.shield; p.shield = 0
                self.deal_damage(p, min(es69, key=lambda o: o.hp), 1, 'skill')
                self.draw(p, x69)
        if p.id == 'wzry-071':
            # 明世隐【临卦】准备阶段：获得所有“卦”
            for o in self.alive_players():
                if o.tokens['卦']:
                    p.hand.extend(o.tokens['卦']); o.tokens['卦'].clear()

        if p.flipped:
            p.flipped = False
            if p.id == 'wzry-019' and p.tokens['星削']:
                self.lose_hp(p, len(p.tokens['星削']))
                p.tokens['星削'].clear()
            return

        if p.id == 'wzry-035':
            ms = p.state['ao_marks']
            pick = '火' if len(self.enemies_of(p)) >= 2 else ('水' if p.hp < p.max_hp else '风')
            ms.append(pick)
            if len(ms) > 2: ms.pop(0)
            p.state['ao_cur'] = pick
            p.state['ao_skill'] = {'火': '掌火', '水': '司雨', '风': '驾风'}[ms[0]] if (len(ms) == 2 and ms[0] == ms[1]) else None

        skip_play = skip_draw = False
        while p.delays:
            dc, dname = p.delays.pop(0)
            if self.try_nullify(p, p):
                self.discard.append(dc); continue
            j = self.judge(p)
            if dname == '乐不思蜀':
                if j[0] != 'H': skip_play = True
                else:
                    for zj in self.alive_players():
                        if zj.id == 'wzry-032':
                            es = self.enemies_of(zj)
                            if es: es[0].delays.append((dc, dname))
                            self.draw(zj, 1); break
            elif dname == '兵粮寸断':
                if j[0] != 'C': skip_draw = True
                else:
                    for zj in self.alive_players():
                        if zj.id == 'wzry-032':
                            es = self.enemies_of(zj)
                            if es: es[0].delays.append((dc, dname))
                            self.draw(zj, 1); break
            self.discard.append(dc)

        # 韩信【无我】：锁定技，若你有“枪”，你跳过摸牌阶段
        if p.id == 'wzry-073' and p.tokens['枪']:
            skip_draw = True
        if not skip_draw:
            extra_d = 0
            if p.id == 'wzry-056' and p.tokens['蜂']:
                x = min(len(p.tokens['蜂']), 2)
                for _ in range(x): self.discard.append(p.tokens['蜂'].pop())
                p.state['rf_dist'] = x; extra_d += x
            if p.id == 'wzry-062' and len(p.tokens['噬']) < 3:
                top3 = [self.draw_one_raw() for _ in range(3)]
                # Keep at most (3 - len(噬)) cards as 噬; prioritize keeping 杀/桃/无懈/酒 in hand
                cap = 3 - len(p.tokens['噬'])
                top3.sort(key=lambda c: (0 if c[2] in ('桃', '无懈可击', '酒', '杀', '火杀', '雷杀') else 1))
                take = 2 if (p.hp <= 2 or len(p.hand) <= 1) else 1
                store = min(cap, max(0, 3 - take))
                take = 3 - store
                for c in top3[:take]:
                    p.hand.append(c); p.cards_drawn += 1
                for c in top3[take:]:
                    p.tokens['噬'].append(c)
            else:
                self.draw(p, max(0, 2 + extra_d - p.marks['凛冬']))

        if not skip_play and p.id != 'wzry-016' and not p.state.get('jingwei'):
            for e in self.enemies_of(p):
                if e.id == 'wzry-058' and e.hand and (e.flipped or len(e.hand) >= 2):
                    p.state['baili_pending'] = (e, e.hand.pop(0))
                if e.id == 'wzry-028' and len(e.hand) >= 2 and random.random() < 0.5:
                    p.hand.append(e.hand.pop(0))
                    p.state['niumo_debuff'] = e
                if e.id == 'wzry-029' and 'shafu' not in e.once_round and e.hand and p.hand:
                    e.once_round.add('shafu')
                    ec, pc = e.hand.pop(0), p.hand.pop(0)
                    self.discard.extend([ec, pc])
                    if ec[1] + (3 if e.mission == 'fail' else 0) > pc[1]:
                        p.hand.append(ec); p.state['shafu_lock'] = True
            if p.tokens['潮']:
                dq = next((o for o in self.allies_of(p) if o.id == 'wzry-046'), None)
                if dq:
                    p.hand.extend(p.tokens['潮']); p.tokens['潮'].clear()
                    self.draw(dq, 1); p.state['daqiao_range_from'] = dq

            self.run_play_phase(p)
            p.state.pop('baili_pending', None)
            p.state.pop('shafu_lock', None)
            p.state.pop('niumo_debuff', None)

        if p.id == 'wzry-016' and p.hand:
            p.tokens['傀'].extend(p.hand); p.hand.clear()
        discarded_cnt = 0
        lim = p.hand_limit()
        # 韩信【无我】：没有“枪”时跳过弃牌阶段
        if p.id == 'wzry-073' and not p.tokens['枪']:
            lim = 9999
        while len(p.hand) > lim:
            dc = p.hand.pop(self.pick_discard_idx(p))
            self.discard.append(dc)
            if dc[2] == '毒' and p.alive:
                self.lose_hp(p, 1)
            discarded_cnt += 1
        if p.id == 'wzry-014' and discarded_cnt > 0:
            cap = math.ceil(len(self.alive_players()) / 2)
            p.shield = min(cap, p.shield + discarded_cnt)
        if discarded_cnt > 0 and self.discard:
            for yg in self.alive_players():
                if yg.id == 'wzry-016' and yg is not p and len(yg.tokens['傀']) < 5:
                    yg.tokens['傀'].append(self.discard[-1]); break

        if p.id == 'wzry-058' and p.used_slash == 0 and not p.flipped:
            p.flipped = True; self.draw(p, 3)
        if p.id == 'wzry-041' and p.hand:
            allies = self.allies_of(p)
            if allies:
                tgt = min(allies, key=lambda a: (0 if a.role == '主公' and a.hp <= 3 else 1, a.hp, len(a.hand)))
                # Always keep at least 1 桃/酒/无懈 if possible; prefer placing 2 non-essential cards as 灵
                safe_idxs = [i for i, c in enumerate(p.hand) if c[2] not in ('桃', '酒', '无懈可击', '毒')]
                chosen = []
                for _ in range(min(2, len(p.hand))):
                    if safe_idxs:
                        pick = safe_idxs.pop()
                        chosen.append(pick)
                    elif len(p.hand) > len(chosen) and len(chosen) == 0:
                        # Must place at least 1 card to stay immune to 【杀】!
                        pick = next((i for i in range(len(p.hand)) if p.hand[i][2] != '毒'), 0)
                        chosen.append(pick)
                for idx in sorted(chosen, reverse=True):
                    tgt.tokens['灵'].append(p.hand.pop(idx))
        if p.id == 'wzry-048' and len(p.hand) >= 4:
            self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
            self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
            p.shield += 1
            allies = self.allies_of(p)
            if allies: allies[0].shield += 1
            p.charge = min(4, p.charge + 1)
        if p.id == 'wzry-035' and p.state.get('ao_fire_targets'):
            t = next(iter(p.state['ao_fire_targets']))
            if t.alive: self.lose_hp(t, 1)
        if p.id == 'wzry-019' and p.tokens['星削']:
            self.lose_hp(p, len(p.tokens['星削'])); p.tokens['星削'].clear()
        if p.id == 'wzry-055' and p.charge >= 4:
            p.charge -= 4
            for _ in range(4):
                j = self.judge(p)
                if is_red(j): p.hp = min(p.max_hp, p.hp + 1)
                else: self.draw(p, 1)
        # 刘邦【霸业】结束阶段（2027-01-01 调整）：弃置至多 X 张牌并获得等量护盾（X=2-当前护盾）
        if p.id == 'wzry-069' and p.alive and p.shield < 2:
            need69 = 2 - p.shield
            gained69 = 0
            for _ in range(need69):
                if not p.hand:
                    break
                idx69 = self.pick_discard_idx(p)
                if p.hand[idx69][2] in ('桃', '酒', '无懈可击', '毒', '刮骨疗毒'):
                    break
                c69 = p.hand.pop(idx69)
                self.discard_from_hand(p, c69, out_of_discard=True)
                gained69 += 1
            p.shield += gained69
        # 刘备【强化】结束阶段：若本回合未以此法弃置过【杀】，从牌堆获得一张【杀】
        if p.id == 'wzry-067' and p.alive and not p.state.get('qianghua_used_turn', False):
            si67 = next((i for i, c in enumerate(self.deck) if c[2] == '杀'), None)
            if si67 is not None:
                p.hand.append(self.deck.pop(si67))
        # 墨子【非攻】限定技：结束阶段开始时，若本回合未造成过伤害，可变更为辅并获得场上的一张装备牌
        if p.id == 'wzry-072' and p.alive and 'feigong' not in p.limited_used and not p.state.get('mo_damage_turn', False):
            eqs72 = []
            enemies72 = set(self.enemies_of(p))
            for o in self.alive_players():
                for slot in ('weapon', 'armor', 'plus1', 'minus1'):
                    c = getattr(o, slot)
                    if c:
                        eqs72.append((o, slot, c))
            if eqs72:
                p.limited_used.add('feigong')
                p.cur_faction = '辅'
                def _eq_rank72(item):
                    ow, sl, _cc = item
                    if ow in enemies72:
                        return 0 if sl in ('weapon', 'armor') else 1
                    return 2 if sl in ('plus1', 'minus1') else 3
                ow72, sl72, cc72 = min(eqs72, key=_eq_rank72)
                setattr(ow72, sl72, None)
                self.on_lose_equip(ow72, sl72)
                p.hand.append(cc72)
        # 嬴政【王权】：回合结束时可以颁布一项新法令（AI 依局势自动选择）
        if p.id == 'wzry-070' and p.alive:
            old_decree = p.state.get('decree')
            if p.hp <= 1 and self.enemies_of(p):
                new_decree = 'shield'
            elif self.armory:
                new_decree = 'wanjian'
            else:
                new_decree = 'attack'
            p.state['decree'] = new_decree
            # 2027-01-02 卡面：若此前已有法令且与新法令不同，你摸一张牌
            if old_decree and new_decree != old_decree:
                self.draw(p, 1)
        if p.id == 'wzry-060' and p.mission == 'active' and p.used_slash >= 3 and p.marks['athena_hit'] >= 2:
            p.mission = 'success'; p.level = 2; p.hp = p.max_hp
        for o in self.alive_players():
            if o.tokens['时波']:
                o.hand.extend(o.tokens['时波']); o.tokens['时波'].clear()
                o.hp = min(o.max_hp, o.hp + 1)
        for gsl in self.alive_players():
            if gsl.id == 'wzry-012' and p.tokens['伞'] and not self.check_win():
                self.discard.append(p.tokens['伞'].pop())
                self.draw(gsl, 1); gsl.used_slash = 0
                self.run_play_phase(gsl); break
        for yg in self.alive_players():
            if yg.id == 'wzry-016' and yg is not p and yg.tokens['傀'] and not yg.state.get('misan_off') and not self.check_win():
                c = yg.tokens['傀'].pop(0)
                if is_slash(c[2]):
                    es = self.enemies_of(yg)
                    if es: self.resolve_slash(yg, min(es, key=lambda x: x.hp), c, counted=False)
                else:
                    self.discard.append(c)
        if p.id == 'wzry-016' and len(self.alive_players()) == 2 and p.tokens['傀']:
            c = p.tokens['傀'].pop(0); es = self.enemies_of(p)
            if is_slash(c[2]) and es: self.resolve_slash(p, es[0], c, counted=False)
            else: self.discard.append(c)

        p.state['in_play_phase'] = False
        p.state['in_own_turn'] = False

    def pick_discard_idx(self, p):
        # Prioritize junk/redundant cards; protect 桃/酒/无懈可击/毒 (毒 triggers HP loss on discard)
        for i, c in enumerate(p.hand):
            if c[2] in ('铁索连环', '桃园结义', '武器', '防具', '+1马', '-1马'):
                return i
        for i, c in enumerate(p.hand):
            if c[2] in ('杀', '火杀', '雷杀') and sum(1 for x in p.hand if is_slash(x[2])) > 1:
                return i
        for i, c in enumerate(p.hand):
            if c[2] not in ('桃', '酒', '无懈可击', '毒', '刮骨疗毒'):
                return i
        for i, c in enumerate(p.hand):
            if c[2] != '毒':
                return i
        return 0

    def mozhongpao(self, p):
        """墨子【重炮】：AI 决定是否在出牌阶段开始前跳过此阶段。返回 True 表示已发动。"""
        enemies = [e for e in self.enemies_of(p) if e.alive]
        if not enemies or not p.hand:
            return False
        shown = p.hand[self.pick_discard_idx(p)]   # 仅展示，不消耗
        # 估算保留出牌阶段的价值
        has_in_rng = any(self.slash_in_range(p, e) for e in enemies)
        play_est = 0.0
        for c in p.hand:
            n = c[2]
            if is_slash(n):
                if has_in_rng:
                    play_est += 1.3
            elif n == '无中生有':
                play_est += 4.0
            elif n in ('顺手牵羊', '过河拆桥'):
                play_est += 1.8
            elif n in ('决斗', '火攻'):
                play_est += 1.2
            elif n == '桃' and p.hp < p.max_hp:
                play_est += 1.8
            elif card_cat(n) == 'equip':
                play_est += 1.2
            elif n in ('乐不思蜀', '兵粮寸断'):
                play_est += 1.8
            elif n in ('南蛮入侵', '万箭齐发'):
                play_est += 1.2
            elif n == '酒':
                play_est += 0.4
        best_ev, best_t = 0.0, None
        for t in enemies:
            x = self.dist(p, t)
            if x <= 0 or x > 6:
                continue
            ps = 1.0 - (0.75 ** x)
            pr = 1.0 - (12.0 / 13.0) ** x
            dmg_v = 1.9 + (5.5 if t.hp <= 1 else (1.2 if t.hp == 2 else 0.0))
            rank_v = 2.4 if t.total_cards() >= 2 else 1.2
            if t.flipped:
                rank_v *= 0.4
            ev = ps * dmg_v + pr * rank_v
            if ev > best_ev:
                best_ev, best_t = ev, t
        if best_t is None or best_ev < 1.0 or best_ev <= play_est * 0.95:
            return False
        x = self.dist(p, best_t)
        revealed = [self.draw_one_raw() for _ in range(x)]
        suit_hit = any(c[0] == shown[0] for c in revealed)
        rank_hit = any(c[1] == shown[1] for c in revealed)
        if suit_hit and p.alive and best_t.alive:
            self.deal_damage(p, best_t, 1, 'skill')
        if rank_hit and p.alive and best_t.alive:
            if best_t.total_cards() >= 2:
                for _ in range(2):
                    if best_t.total_cards() > 0:
                        self.lose_any_card(best_t)
            else:
                best_t.flipped = not best_t.flipped
        self.discard.extend(revealed)
        return True

    def hanxin_beishui(self, p):
        """韩信【背水】：按需移去“枪”，选择无距离/多杀，或背水双选。"""
        if p.id != 'wzry-073' or not p.tokens['枪'] or 'beishui' in p.once_play:
            return
        enemies = self.enemies_of(p)
        if not enemies:
            return
        hand_slashes = sum(1 for c in p.hand if is_slash(c[2]))
        gun_slashes = sum(1 for c in p.tokens['枪'] if is_slash(c[2]))
        total_slashes = hand_slashes + gun_slashes
        if total_slashes <= 0:
            return
        out_range = any(not self.slash_in_range(p, e) for e in enemies)
        need_nodist = out_range
        need_extra = total_slashes >= 2
        n_q = len(p.tokens['枪'])
        if need_nodist and need_extra and n_q >= 2:
            p.tokens['枪'] = p.tokens['枪'][2:]
            p.state['beishui_nodist'] = True
            p.extra_slash += 1
            p.once_play.add('beishui')
        elif need_nodist:
            p.tokens['枪'] = p.tokens['枪'][1:]
            p.state['beishui_nodist'] = True
            p.once_play.add('beishui')
        elif need_extra:
            p.tokens['枪'] = p.tokens['枪'][1:]
            p.extra_slash += 1
            p.once_play.add('beishui')

    def hanxin_play_qiang_response(self, p, need):
        """韩信以“枪”响应需要【杀】/【闪】的牌，并结算【夺命】后续。"""
        qi = next((i for i, c in enumerate(p.tokens['枪']) if c[2] == need), None)
        if qi is None:
            return False
        gc = p.tokens['枪'].pop(qi)
        self.discard.append(gc)
        self.record_card_use(p, gc)
        p.state['duoming_turn'] = self.turn_seq
        if p.state.get('in_own_turn'):
            p.shield += 1
        else:
            cur = self.cur_turn_player
            if (cur is not None and cur.alive and cur is not p and cur.team != p.team
                    and self.slash_in_range(p, cur)):
                self.resolve_slash(p, cur, ('S', 7, '杀'), counted=False)
        return True

    def aoe_respond(self, t, need):
        """响应【南蛮入侵】/【万箭齐发】：手牌响应，或韩信“枪”、明世隐黑“卦”。"""
        hand_ok = self.pop_card(t, (lambda x: is_slash(x[2])) if need == '杀' else (lambda x: x[2] == '闪'))
        if hand_ok:
            self.discard.append(hand_ok)
            self.record_card_use(t, hand_ok)
            return True
        if t.id == 'wzry-073' and self.hanxin_can_duming(t) and any(c[2] == need for c in t.tokens['枪']):
            if self.hanxin_play_qiang_response(t, need):
                return True
        if need == '闪' and t.id == 'wzry-071' and self.ming_use_gua_as_dodge(t):
            return True
        return False

    def hanxin_best_qiang_action(self, p):
        """返回 (ev, action)：韩信本回合以【夺命】使用一张“枪”的最佳动作。"""
        if not self.hanxin_can_duming(p):
            return 0.0, None
        gun = p.tokens['枪']
        enemies = self.enemies_of(p)
        allies = self.allies_of(p, include_self=True)
        base_bonus = 1.2   # 自己回合使用“枪”后获得1点护盾
        best_ev, best_act = 0.0, None
        slash_cap = 99 if (p.weapon and p.weapon[2] == '连弩') else (1 + p.extra_slash)
        nodist = p.state.get('beishui_nodist') or self.has_red_gua(p)
        for qi, gc in enumerate(gun):
            n = gc[2]
            if is_slash(n):
                if p.used_slash >= slash_cap:
                    continue
                targets = [e for e in enemies if (nodist or self.in_range(p, e)) and self.can_target(p, e, n, sole=True)]
                for e in targets:
                    if (n == '杀' and is_black(gc) and e.armor and e.armor[2] == '仁王'
                            and not self.has_black_gua(e)):
                        continue
                    ev = target_value(self, p, e, n, est_dmg=1) + base_bonus
                    if ev > best_ev:
                        best_ev, best_act = ev, ('slash', qi, e)
            elif n == '桃':
                if p.hp < p.max_hp:
                    ev = (4.5 if p.hp <= 2 else 2.6) + base_bonus
                    if ev > best_ev:
                        best_ev, best_act = ev, ('peach', qi)
            elif n == '酒':
                if not p.drunk and any(is_slash(c[2]) for c in p.hand):
                    ev = 1.5 + base_bonus
                    if ev > best_ev:
                        best_ev, best_act = ev, ('wine', qi)
            elif n == '无中生有':
                ev = 5.2 + base_bonus
                if ev > best_ev:
                    best_ev, best_act = ev, ('draw', qi)
            elif card_cat(n) == 'equip':
                slot = None
                if n in ('连弩', '武器'):
                    slot = 'weapon'
                elif n in ('八卦', '仁王', '藤甲'):
                    slot = 'armor'
                elif n == '+1马':
                    slot = 'plus1'
                elif n == '-1马':
                    slot = 'minus1'
                if slot and getattr(p, slot) is None and not (slot == 'weapon' and p.weapon_sealed):
                    ev = 2.0 if n == '藤甲' else 3.0
                    if n == '连弩':
                        ev = 4.0 if sum(1 for c in p.hand if is_slash(c[2])) >= 2 else 2.0
                    ev += base_bonus
                    if ev > best_ev:
                        best_ev, best_act = ev, ('equip', qi, slot)
            elif n == '顺手牵羊':
                for e in enemies:
                    if e.total_cards() > 0 and self.dist(p, e) <= 1 and self.can_target(p, e, n, sole=True):
                        ev = 3.8 + get_threat(e.id) * 0.6 + (1.0 if (e.armor or (e.weapon and e.weapon[2] == '连弩')) else 0.0) + base_bonus
                        if ev > best_ev:
                            best_ev, best_act = ev, ('steal', qi, e)
            elif n == '过河拆桥':
                for e in enemies:
                    if e.total_cards() > 0 and self.can_target(p, e, n, sole=True):
                        ev = 2.6 + get_threat(e.id) * 0.6 + (1.1 if (e.armor or (e.weapon and e.weapon[2] == '连弩')) else 0.0) + base_bonus
                        if ev > best_ev:
                            best_ev, best_act = ev, ('dismantle', qi, e)
            elif n == '决斗':
                my_sl = sum(1 for c in p.hand if is_slash(c[2])) + sum(1 for c in gun if is_slash(c[2]))
                for e in enemies:
                    if self.can_target(p, e, n, sole=True):
                        est_e_s = len(e.hand) * 0.28
                        if my_sl + 0.3 >= est_e_s or p.hp >= 3:
                            ev = (my_sl - est_e_s) * 1.4 + target_value(self, p, e, n) * 0.55 + base_bonus
                            if ev > best_ev:
                                best_ev, best_act = ev, ('duel', qi, e)
            elif n == '火攻':
                my_suits = {c[0] for c in p.hand} | {c[0] for c in gun if c is not gc}
                for e in enemies:
                    if e.hand and self.can_target(p, e, n, sole=True):
                        bonus = 3.5 if (e.armor and e.armor[2] == '藤甲' and not self.has_black_gua(e)) else 0.0
                        ev = len(my_suits) * 0.85 + bonus + target_value(self, p, e, n, est_dmg=(2 if bonus else 1)) * 0.45 + base_bonus
                        if ev > 1.2 and ev > best_ev:
                            best_ev, best_act = ev, ('fire', qi, e)
            elif n in ('南蛮入侵', '万箭齐发'):
                ev = 0.0
                for e in enemies:
                    if self.can_target(p, e, n, sole=False):
                        p_hit = max(0.25, 0.85 - 0.12 * len(e.hand))
                        ev += p_hit * (2.2 + (2.5 if e.hp == 1 else 0.0)) * get_threat(e.id)
                for a in allies:
                    if a is not p:
                        p_hit = max(0.2, 0.8 - 0.12 * len(a.hand))
                        ev -= p_hit * (2.8 + (3.5 if a.hp == 1 else 0.0))
                ev += base_bonus
                if ev > 0.8 and ev > best_ev:
                    best_ev, best_act = ev, ('aoe', qi, n)
            elif n in ('乐不思蜀', '兵粮寸断'):
                for e in enemies:
                    if not any(dn == n for _, dn in e.delays) and (n == '乐不思蜀' or self.dist(p, e) <= 1):
                        ev = 3.0 + get_threat(e.id) * 1.1 + min(len(e.hand), 4) * 0.35 + base_bonus
                        if ev > best_ev:
                            best_ev, best_act = ev, ('delay', qi, e, n)
            elif n == '铁索连环':
                ev = 1.3 + base_bonus
                if ev > best_ev:
                    best_ev, best_act = ev, ('recast', qi)
            elif n == '桃园结义':
                hurt_a = sum(1 for a in allies if a.hp < a.max_hp)
                hurt_e = sum(1 for e in enemies if e.hp < e.max_hp)
                ev = (hurt_a - hurt_e) * 1.3 + base_bonus
                if ev > 1.2 and ev > best_ev:
                    best_ev, best_act = ev, ('taoyuan', qi)
            elif n == '刮骨疗毒':
                for a in allies:
                    if a is not p and a.hp < a.max_hp and self.can_target(p, a, n, sole=True):
                        has_poison = any(x[2] == '毒' for x in a.hand)
                        ev = (5.5 if has_poison else 3.2) + (2.5 if a.hp == 1 else (1.2 if a.hp == 2 else 0.0)) + base_bonus
                        if ev > best_ev:
                            best_ev, best_act = ev, ('guagu', qi, a)
        return best_ev, best_act

    def run_play_phase(self, p):
        if not p.alive or self.check_win():
            return
        p.state['in_play_phase'] = True
        p.state['play_card_count'] = 0
        # 墨子【重炮】：法势力技，出牌阶段开始前，可以跳过此阶段并亮出牌堆顶 X 张牌
        if p.id == 'wzry-072' and p.cur_faction == '法' and p.hand:
            if self.mozhongpao(p):
                p.state['in_play_phase'] = False
                return
        # 韩信【背水】：出牌阶段开始时按需移去“枪”
        if p.id == 'wzry-073' and p.tokens['枪']:
            self.hanxin_beishui(p)
        if p.id == 'wzry-066':
            p.state['badao_used'] = 0
        # 刘备【聚义】：主公技，其他刺势力角色的出牌阶段限一次，可交给刘备一张【杀】然后摸一张牌
        if p.id != 'wzry-067' and p.cur_faction == '刺' and 'juyi' not in p.once_play:
            lb67 = next((o for o in self.alive_players() if o.id == 'wzry-067' and o.role == '主公'), None)
            if lb67 is not None and lb67 is not p and lb67 in self.allies_of(p, include_self=True):
                si67 = next((i for i, c in enumerate(p.hand) if c[2] == '杀'), None)
                if si67 is not None:
                    p.once_play.add('juyi')
                    lb67.hand.append(p.hand.pop(si67))
                    self.draw(p, 1)
        if p.id == 'wzry-005':
            if p.marks['光'] > p.marks['暗']:
                p.state['li_xin'] = '辉耀'; p.extra_slash += max(0, p.marks['光'] - 1)
            else:
                p.state['li_xin'] = '暗影'
                if p.hp < p.max_hp:
                    sc = self.pop_card(p, lambda x: is_slash(x[2]))
                    if sc:
                        self.discard_from_hand(p, sc, out_of_discard=True)
                        self.draw(p, 1); p.hp += 1
        if p.id == 'wzry-017' and p.tokens['镜像']:
            if len(p.hand) == len(p.tokens['镜像']): p.extra_slash += 1
            p.hand, p.tokens['镜像'] = p.tokens['镜像'], p.hand
        if p.id == 'wzry-055' and p.hp >= 2:
            self.lose_hp(p, 1); self.draw(p, 2); p.extra_slash += 1
            if p.hp >= 2 and p.charge <= 2:
                self.lose_hp(p, 1); p.charge = min(4, p.charge + 2)
        if p.id == 'wzry-054' and p.hand:
            es = [e for e in self.enemies_of(p) if e.marks['鹰'] == 0]
            if es: p.hand.pop(0); es[0].marks['鹰'] = 1
        if p.id == 'wzry-031' and p.hand:
            es = self.enemies_of(p)
            if es:
                t = es[0]; t.hand.append(p.hand.pop(0))
                if t.total_cards() >= 2:
                    c1, c2 = self.lose_any_card(t), self.lose_any_card(t)
                    if c1: p.hand.append(c1)
                    if c2: p.hand.append(c2)
        if p.id == 'wzry-043' and p.hand:
            es = [e for e in self.enemies_of(p) if not e.tokens['弹']]
            if es:
                c = p.hand.pop(0); es[0].tokens['弹'].append((c[0], p))
        if p.id == 'wzry-041' and not p.state.get('yao_yang', True) and self.discard:
            ei = next((i for i, c in enumerate(self.discard) if card_cat(c[2]) == 'equip'), None)
            if ei is not None:
                p.hand.append(self.discard.pop(ei)); p.state['yao_yang'] = True
        if p.id == 'wzry-012' and not p.tokens['伞'] and p.hand and not any(o.tokens['伞'] for o in self.alive_players()):
            p.tokens['伞'].append(p.hand.pop(0))
        if p.id == 'wzry-018' and p.awakened:
            for e in self.enemies_of(p):
                if e.tokens['砂']:
                    p.hand.append(e.tokens['砂'].pop())
                    self.deal_damage(p, e, 1, 'skill')
        if p.id == 'wzry-042':
            cost = 2 if p.level == 1 else (1 if p.level in (2, 3) else 0)
            if cost == 0:
                self.draw(p, 1)
                es = self.enemies_of(p)
                if es: self.lose_hp(es[0], 1)
            elif len(p.hand) >= cost + 1:
                for _ in range(cost): self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
                p.level = min(4, p.level + 1)
                es = self.enemies_of(p)
                if es: self.lose_hp(es[0], 1)
        if p.id == 'wzry-027' and p.hand and self.enemies_of(p):
            self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
            t = min(self.enemies_of(p), key=lambda x: x.hp)
            if self.resolve_slash(p, t, ('S', 7, '杀'), counted=False):
                p.charge = min(2, p.charge + 1)
        if p.id == 'wzry-020' and p.charge >= 3 and self.enemies_of(p):
            p.charge -= 3
            self.resolve_slash(p, min(self.enemies_of(p), key=lambda x: x.hp), ('H', 7, '杀'), counted=False, dmg_bonus=1)
        if p.id == 'wzry-048' and p.charge >= 4:
            p.charge -= 4; p.shield = max(p.shield, 3); p.extra_slash += 1; p.flipped = True
        if p.id == 'wzry-014' and p.shield >= 1 and self.enemies_of(p):
            es = [e for e in self.enemies_of(p) if self.slash_in_range(p, e)]
            cnt = min(p.shield, len(es))
            if cnt > 0:
                p.shield -= cnt
                for e in es[:cnt]: self.resolve_slash(p, e, ('S', 7, '杀'), counted=False)
        if p.id == 'wzry-033':
            es = self.enemies_of(p)
            if es: es[0].marks['月'] += 1
            for e in list(es):
                if e.marks['月'] > 0 and not p.state.get('xinyue_lost'):
                    e.marks['月'] = 0; self.resolve_slash(p, e, ('S', 7, '杀'), counted=False)
        if p.id == 'wzry-045':
            for e in self.enemies_of(p):
                used = p.state.setdefault('zhuori_used', set())
                if e.id not in used:
                    used.add(e.id)
                    if self.judge(p)[1] + p.attack_range() >= 13:
                        e.flipped = True
        if p.id == 'wzry-061' and 'tianxiang_play' not in p.once_play and 1 <= len(p.hand) <= 2:
            if p.hp == 1:
                p.once_play.add('tianxiang_play')
                for hc in reversed(p.hand): self.deck.append(hc)
                p.hand.clear()
                p.hp = min(p.max_hp, p.hp + 2)
            elif p.hp <= 2 and self.enemies_of(p) and not any(is_slash(c[2]) for c in p.hand):
                p.once_play.add('tianxiang_play')
                for hc in reversed(p.hand): self.deck.append(hc)
                p.hand.clear()
                p.drunk = True
                top3 = [self.draw_one_raw() for _ in range(3)]
                for c in top3:
                    if is_slash(c[2]):
                        p.hand.append(c); p.cards_drawn += 1
                    else:
                        self.discard.append(c)
            elif p.hp <= 3 and not any(is_slash(c[2]) for c in p.hand) and (p.used_slash == 0 or p.extra_slash > 0):
                tgts = [e for e in self.enemies_of(p) if self.slash_in_range(p, e) and self.can_target(p, e, '杀', sole=True)]
                if tgts:
                    p.once_play.add('tianxiang_play')
                    for hc in reversed(p.hand): self.deck.append(hc)
                    p.hand.clear()
                    tgt = min(tgts, key=lambda e: e.hp)
                    drawn = self.draw_one_raw()
                    tgt.hand.append(drawn); tgt.cards_drawn += 1
                    unblk = (drawn[2] != '闪')
                    self.resolve_slash(p, tgt, ('S', 7, '杀'), counted=True, unblockable=unblk)
        if p.id == 'wzry-062' and p.tokens['噬']:
            near_es = [e for e in self.enemies_of(p) if self.dist(p, e) <= 1 and not e.tokens['噬']]
            if near_es and (len(p.tokens['噬']) >= 2 or p.hp >= 3):
                tgt = max(near_es, key=lambda e: (1 if e.armor else 0, -e.hp))
                tgt.tokens['噬'].extend(p.tokens['噬'])
                p.tokens['噬'].clear()
        if p.id == 'wzry-044':
            p.extra_slash += p.equip_count()
        if p.id == 'wzry-030' and p.tokens['音']:
            seen_suits = {}
            for tc in p.tokens['音']:
                if tc[0] not in seen_suits:
                    seen_suits[tc[0]] = tc
            picked = list(seen_suits.values())[:3]
            if picked:
                for tc in picked:
                    p.tokens['音'].remove(tc)
                    self.discard.append(tc)
                x = len(picked)
                hurt_allies = [a for a in self.allies_of(p, include_self=True) if a.hp < a.max_hp]
                if len(hurt_allies) >= 1 and (p.hp <= 2 or len(hurt_allies) >= 2):
                    healed_other = False
                    for a in hurt_allies[:x]:
                        if a.hp < a.max_hp:
                            a.hp += 1
                            if a is not p: healed_other = True
                    if healed_other: p.flipped = True
                else:
                    for t in list(self.enemies_of(p)[:x]):
                        if self.can_target(p, t, '南蛮入侵', sole=False) and not self.try_nullify(p, t):
                            if not self.aoe_respond(t, '杀'):
                                self.deal_damage(p, t, 1, 'trick', card_name='南蛮入侵')
                if x == 3:
                    self.draw(p, 1)
        if p.id == 'wzry-007' and 'tianren' not in p.limited_used and len(p.hand) >= 2:
            allies = [o for o in self.allies_of(p, include_self=True) if o.hp <= 2 or o.flipped or o.delays]
            if allies:
                p.limited_used.add('tianren')
                for i in range(min(len(allies), len(p.hand) - 1, 4)):
                    self.discard_from_hand(p, p.hand.pop(0), out_of_discard=True)
                    a = allies[i]; a.flipped = False; a.shield += 1; a.delays.clear()

        for _ in range(24):
            if not p.alive or self.check_win():
                return
            enemies = self.enemies_of(p)
            if not enemies:
                return
            allies = self.allies_of(p, include_self=True)

            # Build all legal candidate actions and score their expected net value (greedy optimal choice)
            best_ev = 0.0
            best_act = None

            def consider(ev, act):
                nonlocal best_ev, best_act
                if ev > best_ev:
                    best_ev = ev
                    best_act = act

            # 1) 刮骨疗毒 (heal + safe 毒 purge)
            gg_i = next((i for i, c in enumerate(p.hand) if c[2] == '刮骨疗毒'), None)
            if gg_i is not None:
                for a in allies:
                    if a.hp < a.max_hp and self.can_target(p, a, '刮骨疗毒', sole=True):
                        has_poison = any(x[2] == '毒' for x in a.hand)
                        ev = (5.5 if has_poison else 3.2) + (2.5 if a.hp == 1 else (1.2 if a.hp == 2 else 0.0)) + (1.2 if a.role == '主公' else 0.0)
                        consider(ev, ('guagu', gg_i, a))

            # 2) 桃 (eat immediately if low HP; hold if healthy unless excess)
            peach_i = next((i for i, c in enumerate(p.hand) if c[2] == '桃'), None)
            if peach_i is not None and p.hp < p.max_hp:
                peach_cnt = sum(1 for c in p.hand if c[2] == '桃')
                ev = 4.5 if p.hp <= 2 else (2.8 if peach_cnt >= 2 or len(p.hand) > p.hand_limit() else 1.8)
                consider(ev, ('peach', peach_i, p))

            # 3) 无中生有 (strong card advantage)
            wz_i = next((i for i, c in enumerate(p.hand) if c[2] == '无中生有'), None)
            if wz_i is not None:
                consider(5.0, ('wuzhong', wz_i, p))

            # 4) 装备 (prioritize useful slots)
            for slot, names, base_ev in (
                ('weapon', ('连弩', '武器'), 3.4),
                ('armor', ('八卦', '仁王', '藤甲'), 3.2),
                ('plus1', ('+1马',), 2.3),
                ('minus1', ('-1马',), 2.2),
            ):
                if slot == 'weapon' and p.weapon_sealed:
                    continue
                if getattr(p, slot) is None:
                    ei = next((i for i, c in enumerate(p.hand) if c[2] in names), None)
                    if ei is not None:
                        ev = base_ev
                        if p.hand[ei][2] == '连弩':
                            slashes = sum(1 for c in p.hand if is_slash(c[2]))
                            ev = 4.4 if slashes >= 2 else 1.6
                        elif p.hand[ei][2] == '藤甲':
                            ev = 2.0
                        consider(ev, ('equip', ei, slot))

            # 5) 延时锦囊 (乐不思蜀 / 兵粮寸断) on highest-threat enemy
            for dname in ('乐不思蜀', '兵粮寸断'):
                di = next((i for i, c in enumerate(p.hand) if c[2] == dname), None)
                if di is not None:
                    for e in enemies:
                        if not any(dn == dname for _, dn in e.delays) and (dname == '乐不思蜀' or self.dist(p, e) <= 1):
                            ev = 3.0 + get_threat(e.id) * 1.1 + min(len(e.hand), 4) * 0.35
                            consider(ev, ('delay', di, e, dname))

            # 6) 顺手牵羊 / 过河拆桥 (prioritize enemy armor/weapon or high-threat hand)
            for tname in ('顺手牵羊', '过河拆桥'):
                ti = next((i for i, c in enumerate(p.hand) if c[2] == tname), None)
                if ti is not None:
                    base = 3.7 if tname == '顺手牵羊' else 2.5
                    for e in enemies:
                        if e.total_cards() > 0 and (tname == '过河拆桥' or self.dist(p, e) <= 1) and self.can_target(p, e, tname, sole=True):
                            eq_bonus = 1.1 if (e.armor or (e.weapon and e.weapon[2] == '连弩')) else 0.0
                            ev = base + get_threat(e.id) * 0.6 + eq_bonus + (1.0 if len(e.hand) == 1 else 0.0)
                            consider(ev, ('steal_dismantle', ti, e, tname))

            # 7) 南蛮入侵 / 万箭齐发 (score net EV across enemies minus allies!)
            for aname in ('南蛮入侵', '万箭齐发'):
                ai = next((i for i, c in enumerate(p.hand) if c[2] == aname), None)
                if ai is not None:
                    ev = 0.0
                    for e in enemies:
                        if self.can_target(p, e, aname, sole=False):
                            p_hit = max(0.25, 0.85 - 0.12 * len(e.hand))
                            ev += p_hit * (2.2 + (2.5 if e.hp == 1 else 0.0)) * get_threat(e.id)
                    for a in allies:
                        if a is not p:
                            p_hit = max(0.2, 0.8 - 0.12 * len(a.hand))
                            ev -= p_hit * (2.8 + (3.5 if a.hp == 1 else 0.0))
                    if ev > 0.6:
                        consider(ev, ('aoe', ai, aname))

            # 8) 决斗 (only if we have >= enemy's likely slashes or lethal)
            duel_i = next((i for i, c in enumerate(p.hand) if c[2] == '决斗'), None)
            if duel_i is not None:
                my_slashes = sum(1 for c in p.hand if is_slash(c[2]))
                for e in enemies:
                    if self.can_target(p, e, '决斗', sole=True):
                        est_e_s = len(e.hand) * 0.28
                        if my_slashes + 0.3 >= est_e_s or p.hp >= 3:
                            ev = (my_slashes - est_e_s) * 1.4 + target_value(self, p, e, '决斗') * 0.55
                            consider(ev, ('duel', duel_i, e))

            # 9) 火攻 (prioritize suit match + 藤甲 target!)
            hg_i = next((i for i, c in enumerate(p.hand) if c[2] == '火攻'), None)
            if hg_i is not None:
                my_suits = {c[0] for i, c in enumerate(p.hand) if i != hg_i}
                for e in enemies:
                    if e.hand and self.can_target(p, e, '火攻', sole=True):
                        bonus = 3.5 if (e.armor and e.armor[2] == '藤甲' and not self.has_black_gua(e)) else 0.0
                        suit_ev = len(my_suits) * 0.85
                        ev = suit_ev + bonus + target_value(self, p, e, '火攻', est_dmg=(2 if bonus else 1)) * 0.45
                        if ev > 1.2:
                            consider(ev, ('fire_atk', hg_i, e))

            # 10) 铁索连环 (recast to draw 1 when no fire/thunder synergy)
            ts_i = next((i for i, c in enumerate(p.hand) if c[2] == '铁索连环'), None)
            if ts_i is not None:
                consider(1.1, ('recast', ts_i))

            # 11) 杀 (best card + best target + smart 酒 combo!)
            slash_cap = 99 if (p.weapon and p.weapon[2] == '连弩') else (1 + p.extra_slash)
            if p.used_slash < slash_cap:
                yy_no_dist = (p.id == 'wzry-064' and 'duanyue' not in p.once_play and p.state.get('play_card_count', 0) >= 2)
                hs_nodist = (p.id == 'wzry-073' and p.state.get('beishui_nodist'))
                in_rng = list(enemies) if (yy_no_dist or hs_nodist) else [e for e in enemies if self.slash_in_range(p, e)]
                if in_rng:
                    cand_slashes = [(i, c, False) for i, c in enumerate(p.hand) if is_slash(c[2])]
                    if p.id == 'wzry-064':
                        for i, c in enumerate(p.hand):
                            if c[2] in ('过河拆桥', '顺手牵羊', '决斗', '火攻'):
                                cand_slashes.append((i, (c[0], c[1], '杀'), ('zhuxing', c[2])))
                    if not cand_slashes:
                        if p.id == 'wzry-003' and 'zhanfang' not in p.once_play:
                            ri = next((i for i, c in enumerate(p.hand) if is_red(c)), None)
                            if ri is not None: cand_slashes.append((ri, p.hand[ri], True))
                        elif p.id == 'wzry-036':
                            fi = next((i for i, c in enumerate(p.hand) if c[2] == '闪'), None)
                            if fi is not None: cand_slashes.append((fi, (p.hand[fi][0], p.hand[fi][1], '杀'), True))
                        elif p.id == 'wzry-045':
                            wi = next((i for i, c in enumerate(p.hand) if c[2] in ('武器', '连弩')), None)
                            if wi is not None: cand_slashes.append((wi, (p.hand[wi][0], p.hand[wi][1], '杀'), True))
                        elif p.id == 'wzry-060' and 'guanchuan' not in p.once_play:
                            bi = next((i for i, c in enumerate(p.hand) if card_cat(c[2]) == 'basic' or (p.level == 2)), None)
                            if bi is not None: cand_slashes.append((bi, (p.hand[bi][0], p.hand[bi][1], '杀'), True))
                    # 嬴政【王权·万剑归一】：需要【杀】时可以使用军械库中的一张【杀】（无手牌【杀】时启用）
                    if not cand_slashes and self.yingzheng_decree() == 'wanjian':
                        arm_i = next((i for i, c in enumerate(self.armory) if is_slash(c[2])), None)
                        if arm_i is not None:
                            for e in in_rng:
                                if not self.can_target(p, e, '杀', sole=True):
                                    continue
                                ev = target_value(self, p, e, '杀', est_dmg=1)
                                if ev > 0:
                                    consider(ev * 0.9, ('armory_slash', arm_i, e))
                    has_wine = (not p.drunk) and any(c[2] == '酒' for c in p.hand)
                    for si, sc, conv in cand_slashes:
                        for e in in_rng:
                            if not self.can_target(p, e, sc[2], sole=True):
                                continue
                            if sc[2] == '杀' and is_black(sc) and e.armor and e.armor[2] == '仁王' and not self.has_black_gua(e):
                                continue
                            est_d = (2 if has_wine else 1) + (1 if (sc[2] == '火杀' and e.armor and e.armor[2] == '藤甲' and not self.has_black_gua(e)) else 0)
                            ev = target_value(self, p, e, sc[2], est_dmg=est_d)
                            if sc[2] == '火杀' and p.id == 'wzry-056':
                                ev += 1.2
                            if ev > 0:
                                consider(ev, ('slash', si, sc, e, conv, has_wine and len(e.hand) <= 2))

            # 12) 曹操【争霸】：移去1枚“浴”，视为使用无距离限制的【杀】
            if p.id == 'wzry-066' and p.awakened and p.marks['浴'] > 0 and 'zhengba' not in p.once_play:
                for e in enemies:
                    if self.can_target(p, e, '杀', sole=True):
                        ev = target_value(self, p, e, '杀', est_dmg=1)
                        if ev > 0:
                            consider(ev * 0.95, ('zhengba', e))

            # 13) 孙权【千锋】：弃置所有手牌，选择座次连续的至多三名其他角色（远程→万箭齐发；近战→防具失效+南蛮入侵）
            if p.id == 'wzry-068' and p.hand and 'qianfeng' not in p.once_play:
                others_q = [o for o in self.alive_players() if o is not p]
                n_q = len(others_q)
                if n_q:
                    best_q = None
                    best_q_ev = 0.8
                    melee_q = p.state.get('sunquan_melee', False)
                    for length in range(1, min(3, n_q) + 1):
                        for st_q in range(n_q):
                            blk = [others_q[(st_q + k) % n_q] for k in range(length)]
                            if len({t.seat for t in blk}) < length:
                                continue
                            ev = -0.55 * len(p.hand)
                            has_enemy = False
                            for t in blk:
                                p_hit = max(0.25, 0.85 - 0.12 * len(t.hand))
                                if t in enemies:
                                    has_enemy = True
                                    ev += p_hit * (2.2 + (2.5 if t.hp == 1 else 0.0)) * get_threat(t.id)
                                    if melee_q:
                                        ev += p_hit * 0.8
                                else:
                                    ev -= p_hit * (2.8 + (3.5 if t.hp == 1 else 0.0))
                            if has_enemy and ev > best_q_ev:
                                best_q_ev = ev
                                best_q = blk
                    if best_q is not None:
                        consider(best_q_ev, ('qianfeng', best_q))

            # 14) 嬴政【至尊】：当前法令为“万剑归一”时，将军械库中的牌当【杀】依次对目标使用
            if p.id == 'wzry-070' and p.state.get('decree') == 'wanjian' and self.armory and 'zunzhi' not in p.once_play:
                alive_ord = self.alive_players()
                for e in enemies:
                    if not e.alive or e is p:
                        continue
                    for direction_z in (1, -1):
                        ev = 0.0
                        cur_z = e
                        steps = 0
                        while steps < min(len(self.armory), 8) and cur_z is not p and cur_z.alive:
                            if cur_z in enemies:
                                ev += target_value(self, p, cur_z, '杀') * 0.55 + 0.5
                            else:
                                ev -= target_value(self, p, cur_z, '杀') * 0.65 + 0.8
                            steps += 1
                            if cur_z not in alive_ord:
                                break
                            cur_z = alive_ord[(alive_ord.index(cur_z) + direction_z) % len(alive_ord)]
                        ev -= 0.25 * min(len(self.armory), 6)
                        if ev > 1.2:
                            consider(ev, ('zunzhi', e, direction_z))

            # 15) 明世隐【临卦】：将至多两张颜色不同的手牌分别置于不同其他角色的武将牌上
            if p.id == 'wzry-071' and 'linhua' not in p.once_play and p.hand:
                allies_a = [a for a in self.allies_of(p) if a.alive]
                enemies_a = [e for e in enemies if e.alive]
                def _gua_val(c):
                    n = c[2]
                    if n in ('桃', '酒', '无懈可击', '刮骨疗毒'):
                        return 4
                    if n == '毒':
                        return 9
                    if n == '无中生有':
                        return 5
                    if is_slash(n):
                        return 2
                    return 1
                red_c = [i for i, c in enumerate(p.hand) if is_red(c) and c[2] != '毒']
                black_c = [i for i, c in enumerate(p.hand) if is_black(c) and c[2] != '毒']
                red_idx = min(red_c, key=lambda i: _gua_val(p.hand[i])) if red_c else None
                black_idx = min(black_c, key=lambda i: _gua_val(p.hand[i])) if black_c else None
                red_t = None
                black_t = None
                if red_idx is not None and allies_a:
                    red_t = max(allies_a, key=lambda a: (get_threat(a.id), sum(1 for c in a.hand if is_slash(c[2])), a.hp))
                if black_idx is not None and enemies_a:
                    black_t = max(enemies_a, key=lambda e: ((1 if (e.armor and not self.has_black_gua(e)) else 0), get_threat(e.id), len(e.hand)))
                if red_t is not None and black_t is not None and red_t is black_t:
                    black_t = next((e for e in enemies_a if e is not red_t), None)
                picks_h = []
                if red_t is not None:
                    picks_h.append((red_idx, red_t))
                if black_t is not None:
                    picks_h.append((black_idx, black_t))
                if picks_h:
                    ev_h = 0.0
                    if red_t is not None:
                        ev_h += 1.0
                    if black_t is not None:
                        ev_h += 1.4 + (0.8 if (black_t.armor and not self.has_black_gua(black_t)) else 0.0) + (0.4 if len(black_t.hand) >= 2 else 0.0)
                    consider(ev_h, ('linhua', picks_h))

            # 16) 韩信【夺命】：使用一张“枪”
            if p.id == 'wzry-073' and self.hanxin_can_duming(p):
                ev_q, act_q = self.hanxin_best_qiang_action(p)
                if act_q is not None and ev_q > 0:
                    consider(ev_q, ('qiang', act_q))

            # 17) 张良【言灵】：展示所有手牌（花色各不相同），令一名角色摸 4-X 张并翻面
            if p.id == 'wzry-074' and p.state.get('yanling') and 'yanling' not in p.once_play and 1 <= len(p.hand) <= 4:
                suits_y = [c[0] for c in p.hand]
                if len(set(suits_y)) == len(suits_y):
                    n_show = len(p.hand)
                    for t in enemies:
                        if t.alive and not t.flipped:
                            ev_y = 2.0 + 0.35 * len(t.hand) - 0.45 * (4 - n_show) + get_threat(t.id) * 0.8
                            if ev_y > 1.6:
                                consider(ev_y, ('yanling', t))
                    for a in self.allies_of(p, include_self=True):
                        if a.alive and a.flipped:
                            ev_y = 2.8 + 0.3 * (4 - n_show)
                            consider(ev_y, ('yanling', a))

            if best_act is None:
                break

            kind = best_act[0]
            zl_tgts = []
            zl_hit = None
            prev_zl = None
            # 张良【咒令】：先记录本张牌的目标与可触发对象，待牌结算后再造成伤害（避免结算中手牌变化导致索引失效）
            if p.id == 'wzry-074':
                if kind == 'slash':
                    zl_tgts = [best_act[3]]
                elif kind in ('steal_dismantle', 'duel', 'fire_atk', 'delay', 'guagu'):
                    zl_tgts = [best_act[2]]
                elif kind == 'aoe':
                    zl_tgts = [o for o in self.alive_players() if o is not p]
                elif kind == 'armory_slash':
                    zl_tgts = [best_act[2]]
                if zl_tgts:
                    prev_zl = p.state.setdefault('zl_targets', set())
                    if 'zhouling' not in p.once_play:
                        for tz in zl_tgts:
                            if tz in prev_zl and tz.alive and tz is not p and tz.team != p.team:
                                zl_hit = tz
                                break
            if kind == 'guagu':
                _, idx, tgt = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if not self.try_nullify(p, tgt):
                    tgt.hp = min(tgt.max_hp, tgt.hp + 1)
                    for ti, tc in enumerate(tgt.hand):
                        if tc[2] == '毒':
                            self.discard.append(tgt.hand.pop(ti)); break
                    if self.mode != 'team' and tgt.role == '主公' and p is not tgt:
                        p.known_loyal = True
            elif kind == 'peach':
                _, idx, tgt = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); tgt.hp = min(tgt.max_hp, tgt.hp + 1); self.record_card_use(p, c)
            elif kind == 'wuzhong':
                _, idx, _ = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if p.id == 'wzry-056':
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                if not self.try_nullify(p, p): self.draw(p, 2)
            elif kind == 'equip':
                _, idx, slot = best_act
                c = p.hand.pop(idx)
                setattr(p, slot, c); self.record_card_use(p, c)
            elif kind == 'delay':
                _, idx, tgt, dname = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c); tgt.delays.append((c, dname))
                if self.mode != 'team' and tgt.role == '主公' and p is not tgt: p.known_rebel = True
            elif kind == 'steal_dismantle':
                _, idx, tgt, tname = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if p.id == 'wzry-056':
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                if not self.try_nullify(p, tgt):
                    got = self.lose_any_card(tgt, prefer_equip=bool(tgt.armor or (tgt.weapon and tgt.weapon[2]=='连弩')))
                    if tname == '顺手牵羊' and got:
                        p.hand.append(got)
            elif kind == 'aoe':
                _, idx, aname = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if p.id == 'wzry-056':
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                need = '杀' if aname == '南蛮入侵' else '闪'
                for t in list(self.alive_players()):
                    if t is p or not t.alive: continue
                    if self.can_target(p, t, aname, sole=False) and not self.try_nullify(p, t):
                        if not self.aoe_respond(t, need):
                            self.deal_damage(p, t, 1, 'trick', card_name=aname)
            elif kind == 'duel':
                _, idx, tgt = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if p.id == 'wzry-056':
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                if not self.try_nullify(p, tgt):
                    turn_d = tgt
                    while True:
                        sc_d = self.pop_card(turn_d, lambda x: is_slash(x[2]))
                        if not sc_d:
                            self.deal_damage(p if turn_d is tgt else tgt, turn_d, 1, 'trick', card_name='决斗'); break
                        self.discard.append(sc_d)
                        turn_d = p if turn_d is tgt else tgt
            elif kind == 'fire_atk':
                _, idx, tgt = best_act
                c = p.hand.pop(idx)
                self.discard.append(c); self.record_card_use(p, c)
                if p.id == 'wzry-056':
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                if tgt.hand and not self.try_nullify(p, tgt):
                    shown = random.choice(tgt.hand)
                    match = self.pop_card(p, lambda x: x[0] == shown[0])
                    if match:
                        self.discard_from_hand(p, match, out_of_discard=True)
                        self.deal_damage(p, tgt, 1, 'trick', elem='fire', card_name='火攻')
            elif kind == 'recast':
                _, idx = best_act
                self.discard.append(p.hand.pop(idx)); self.draw(p, 1)
            elif kind == 'linhua':
                _, picks_h = best_act
                p.once_play.add('linhua')
                chosen_h = [(ih, th) for ih, th in picks_h if 0 <= ih < len(p.hand) and th.alive]
                for ih, th in sorted(chosen_h, key=lambda x: -x[0]):
                    if 0 <= ih < len(p.hand) and th.alive:
                        th.tokens['卦'].append(p.hand.pop(ih))
            elif kind == 'zhengba':
                _, tgt = best_act
                if not p.alive or not tgt.alive:
                    continue
                p.once_play.add('zhengba')
                p.marks['浴'] -= 1
                dealt_zb = self.resolve_slash(p, tgt, ('S', 7, '杀'), counted=False)
                if dealt_zb and p.alive and p.hp < p.max_hp:
                    p.hp = min(p.max_hp, p.hp + 1)
            elif kind == 'qianfeng':
                _, blk_q = best_act
                p.once_play.add('qianfeng')
                hand_cards = p.hand[:]
                p.hand.clear()
                for hc in hand_cards:
                    self.discard_from_hand(p, hc, out_of_discard=True)
                if not p.state.get('sunquan_melee', False):
                    missed_q = 0
                    for t in blk_q:
                        if not t.alive:
                            continue
                        took_q = False
                        if self.can_target(p, t, '万箭齐发', sole=False) and not self.try_nullify(p, t):
                            if not self.aoe_respond(t, '闪'):
                                took_q = self.deal_damage(p, t, 1, 'trick', card_name='万箭齐发') > 0
                        if not took_q:
                            missed_q += 1
                    # 2027-01-01 调整：每有一名目标未受到此牌造成的伤害，摸一张牌
                    if missed_q > 0 and p.alive:
                        self.draw(p, missed_q)
                else:
                    saved_armor = []
                    for t in blk_q:
                        if t.alive:
                            saved_armor.append((t, t.armor))
                            t.armor = None    # 防具失效（简化：持续到本次千锋结算结束）
                    for t in blk_q:
                        if not t.alive:
                            continue
                        if self.can_target(p, t, '南蛮入侵', sole=False) and not self.try_nullify(p, t):
                            if not self.aoe_respond(t, '杀'):
                                if self.deal_damage(p, t, 1, 'trick', card_name='南蛮入侵') > 0 and p.alive:
                                    self.draw(p, 1)
                    for t, ar in saved_armor:
                        t.armor = ar
            elif kind == 'zunzhi':
                _, tgt_z, direction_z = best_act
                p.once_play.add('zunzhi')
                cur_z = tgt_z
                guard_z = 0
                while self.armory and cur_z is not p and cur_z.alive and guard_z < 24:
                    guard_z += 1
                    cz = self.armory.pop()
                    self.discard.append(cz)
                    self.record_card_use(p, cz, converted=True)
                    p.state.pop('last_slash_dodged', None)
                    self.resolve_slash(p, cur_z, (cz[0], cz[1], '杀'), counted=False)
                    dodged_z = p.state.pop('last_slash_dodged', False)
                    if not dodged_z:
                        alive_now_z = self.alive_players()
                        if not alive_now_z:
                            break
                        if cur_z in alive_now_z:
                            iz = alive_now_z.index(cur_z)
                        else:
                            pos_z = len(alive_now_z)
                            for jz, oz in enumerate(alive_now_z):
                                if oz.seat > cur_z.seat:
                                    pos_z = jz
                                    break
                            iz = pos_z - 1 if direction_z == 1 else pos_z
                        cur_z = alive_now_z[(iz + direction_z) % len(alive_now_z)]
            elif kind == 'armory_slash':
                _, ai_arm, tgt_a = best_act
                if ai_arm >= len(self.armory) or not tgt_a.alive:
                    continue
                sc_a = self.armory.pop(ai_arm)
                self.discard.append(sc_a)
                self.record_card_use(p, sc_a)
                self.resolve_slash(p, tgt_a, sc_a, counted=True)
                yz_draw = next((o for o in self.alive_players() if o.id == 'wzry-070'), None)
                if yz_draw is not None and yz_draw is not p and yz_draw.alive:
                    self.draw(yz_draw, 1)
            elif kind == 'qiang':
                _, act_q = best_act
                ak = act_q[0]
                qi = act_q[1]
                if qi >= len(p.tokens['枪']):
                    continue
                gc = p.tokens['枪'].pop(qi)
                p.state['duoming_turn'] = self.turn_seq
                if ak == 'slash':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    self.resolve_slash(p, tgt_q, gc, counted=True)
                elif ak == 'peach':
                    self.discard.append(gc); self.record_card_use(p, gc)
                    p.hp = min(p.max_hp, p.hp + 1)
                elif ak == 'wine':
                    self.discard.append(gc); self.record_card_use(p, gc)
                    p.drunk = True
                elif ak == 'draw':
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if not self.try_nullify(p, p):
                        self.draw(p, 2)
                elif ak == 'equip':
                    slot_q = act_q[2]
                    setattr(p, slot_q, gc); self.record_card_use(p, gc)
                elif ak == 'steal':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if not self.try_nullify(p, tgt_q):
                        got_q = self.lose_any_card(tgt_q, prefer_equip=bool(tgt_q.armor or (tgt_q.weapon and tgt_q.weapon[2] == '连弩')))
                        if got_q:
                            p.hand.append(got_q)
                elif ak == 'dismantle':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if not self.try_nullify(p, tgt_q):
                        self.lose_any_card(tgt_q, prefer_equip=bool(tgt_q.armor or (tgt_q.weapon and tgt_q.weapon[2] == '连弩')))
                elif ak == 'duel':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if not self.try_nullify(p, tgt_q):
                        turn_d = tgt_q
                        while True:
                            sc_d = self.pop_card(turn_d, lambda x: is_slash(x[2]))
                            if not sc_d:
                                self.deal_damage(p if turn_d is tgt_q else tgt_q, turn_d, 1, 'trick', card_name='决斗'); break
                            self.discard.append(sc_d)
                            turn_d = p if turn_d is tgt_q else tgt_q
                elif ak == 'fire':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if tgt_q.hand and not self.try_nullify(p, tgt_q):
                        shown = random.choice(tgt_q.hand)
                        match = self.pop_card(p, lambda x: x[0] == shown[0])
                        if match:
                            self.discard_from_hand(p, match, out_of_discard=True)
                            self.deal_damage(p, tgt_q, 1, 'trick', elem='fire', card_name='火攻')
                elif ak == 'aoe':
                    aname = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    need = '杀' if aname == '南蛮入侵' else '闪'
                    for t in list(self.alive_players()):
                        if t is p or not t.alive: continue
                        if self.can_target(p, t, aname, sole=False) and not self.try_nullify(p, t):
                            if not self.aoe_respond(t, need):
                                self.deal_damage(p, t, 1, 'trick', card_name=aname)
                elif ak == 'delay':
                    tgt_q, dname = act_q[2], act_q[3]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    tgt_q.delays.append((gc, dname))
                    if self.mode != 'team' and tgt_q.role == '主公' and p is not tgt_q:
                        p.known_rebel = True
                elif ak == 'recast':
                    self.discard.append(gc); self.draw(p, 1)
                elif ak == 'taoyuan':
                    self.discard.append(gc); self.record_card_use(p, gc)
                    for t in list(self.alive_players()):
                        if t.alive:
                            t.hp = min(t.max_hp, t.hp + 1)
                elif ak == 'guagu':
                    tgt_q = act_q[2]
                    self.discard.append(gc); self.record_card_use(p, gc)
                    if not self.try_nullify(p, tgt_q):
                        tgt_q.hp = min(tgt_q.max_hp, tgt_q.hp + 1)
                        for ti, tc in enumerate(tgt_q.hand):
                            if tc[2] == '毒':
                                self.discard.append(tgt_q.hand.pop(ti)); break
                        if self.mode != 'team' and tgt_q.role == '主公' and p is not tgt_q:
                            p.known_loyal = True
                # 夺命后续：自己的回合使用“枪”后获得1点护盾
                if p.alive and p.state.get('in_own_turn'):
                    p.shield += 1
            elif kind == 'yanling':
                _, tgt_y = best_act
                p.once_play.add('yanling')
                n_show = len(p.hand)
                draw_n = 4 - n_show
                if draw_n > 0 and tgt_y.alive:
                    self.draw(tgt_y, draw_n)
                if tgt_y.alive:
                    tgt_y.flipped = not tgt_y.flipped
            elif kind == 'slash':
                _, idx, sc, tgt, conv, use_wine = best_act
                if idx >= len(p.hand):
                    continue
                p.hand.pop(idx)
                if use_wine and not p.drunk:
                    jc = self.pop_card(p, lambda x: x[2] == '酒')
                    if jc:
                        self.discard.append(jc); p.drunk = True; self.record_card_use(p, jc)
                if p.id == 'wzry-003' and conv:
                    p.once_play.add('zhanfang'); p.state['zhanfang_card'] = sc
                elif p.id == 'wzry-036' and conv:
                    p.state['huopao_slash'] = True
                elif p.id == 'wzry-045' and conv:
                    p.marks['日'] += 1
                elif p.id == 'wzry-060' and conv:
                    p.once_play.add('guanchuan')
                if p.id == 'wzry-056' and sc[2] == '火杀':
                    self.discard.append(sc); self.record_card_use(p, sc, converted=True)
                    self.draw(p, 1)
                    if p.hand: p.tokens['蜂'].append(p.hand.pop(0))
                    if tgt.hand and self.can_target(p, tgt, '火攻', sole=True):
                        shown = random.choice(tgt.hand)
                        mc = self.pop_card(p, lambda x: x[0] == shown[0])
                        if mc:
                            self.discard_from_hand(p, mc, out_of_discard=True)
                            self.deal_damage(p, tgt, 1, 'trick', elem='fire', card_name='火攻')
                    continue
                yy_zx = conv[1] if (isinstance(conv, tuple) and conv[0] == 'zhuxing') else None
                is_conv = bool(conv) and yy_zx is None
                # 嬴政【王权·剑为攻】：所有角色使用的非转化【杀】进入弃牌堆前，置于军械库
                if self.yingzheng_decree() == 'attack' and not is_conv and len(self.armory) < self.armory_cap():
                    self.armory.append(sc)
                else:
                    self.discard.append(sc)
                self.record_card_use(p, sc, converted=is_conv)
                unblk = p.state.pop('next_unblockable', False)
                yy_ign = False
                yy_bonus = 0
                yy_nth = 0
                if p.id == 'wzry-064' and 'duanyue' not in p.once_play:
                    p.once_play.add('duanyue')
                    yy_nth = p.state.get('play_card_count', 1)
                    if yy_nth >= 3:
                        yy_ign = True
                        if tgt.hp <= 2:
                            yy_bonus = 1
                dealt_ok = self.resolve_slash(p, tgt, sc, counted=not is_conv, dmg_bonus=yy_bonus, unblockable=unblk, ignore_armor=yy_ign)
                if yy_nth == 1:
                    for ex in list(self.enemies_of(p)):
                        if ex is not tgt and ex.alive and self.dist(p, ex) <= 1:
                            self.resolve_slash(p, ex, sc, counted=False, unblockable=unblk)
                elif yy_nth == 2 and dealt_ok and p.alive:
                    if p.hp < p.max_hp:
                        p.hp += 1
                    else:
                        p.shield += 1
                if yy_zx and p.alive and tgt.alive:
                    if yy_zx == '过河拆桥' and tgt.total_cards() > 0:
                        if not self.try_nullify(p, tgt):
                            self.lose_any_card(tgt, prefer_equip=bool(tgt.armor))
                    elif yy_zx == '顺手牵羊' and tgt.total_cards() > 0 and self.dist(p, tgt) <= 1:
                        if not self.try_nullify(p, tgt):
                            got = self.lose_any_card(tgt, prefer_equip=bool(tgt.armor))
                            if got: p.hand.append(got)
                    elif yy_zx == '决斗':
                        if not self.try_nullify(p, tgt):
                            turn_d = tgt
                            while True:
                                sc_d = self.pop_card(turn_d, lambda x: is_slash(x[2]))
                                if not sc_d:
                                    self.deal_damage(p if turn_d is tgt else tgt, turn_d, 1, 'trick', card_name='决斗'); break
                                self.discard.append(sc_d)
                                turn_d = p if turn_d is tgt else tgt
                    elif yy_zx == '火攻' and tgt.hand:
                        if not self.try_nullify(p, tgt):
                            shown = random.choice(tgt.hand)
                            match = self.pop_card(p, lambda x: x[0] == shown[0])
                            if match:
                                self.discard_from_hand(p, match, out_of_discard=True)
                                self.deal_damage(p, tgt, 1, 'trick', elem='fire', card_name='火攻')
                p.state['huopao_slash'] = False

            # 张良【咒令】结算：本阶段首次有目标重复成为目标时，对其造成1点伤害
            if p.id == 'wzry-074' and zl_tgts:
                if zl_hit is not None and p.alive and 'zhouling' not in p.once_play and zl_hit.alive:
                    p.once_play.add('zhouling')
                    self.deal_damage(p, zl_hit, 1, 'skill')
                prev_zl.update(t for t in zl_tgts if t.alive)

        if p.id == 'wzry-046' and p.hand:
            cnt = min(len(p.hand) - 1 if len(p.hand) > 1 else 0, 3)
            allies = self.allies_of(p)
            target = allies[0] if allies else p
            for _ in range(cnt):
                target.tokens['潮'].append(p.hand.pop(0))

    def play(self):
        while self.round_num <= self.max_rounds and not self.check_win():
            for p in self.players:
                if not p.alive: continue
                self.run_turn(p)
                if self.check_win(): break
            self.round_num += 1
        if self.winner is None:
            if self.mode == 'team':
                s0 = sum(p.hp + len(p.hand) * 0.25 for p in self.players if p.alive and p.team == 0)
                s1 = sum(p.hp + len(p.hand) * 0.25 for p in self.players if p.alive and p.team == 1)
                self.winner = 0 if s0 >= s1 else 1
            else:
                # Issue #1 审阅：达到 max_rounds 仍未分胜负时记为平局（不计入胜负与身份均值）
                return None
        return self.winner


def wilson_ci(wins, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = wins / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / denom
    return round(center * 100, 2), round(half * 100, 2)


def role_won(role, winner):
    if winner == '主忠':
        return role in ('主公', '忠臣')
    if winner == '反贼':
        return role == '反贼'
    if winner == '内奸':
        return role == '内奸'
    return False

import argparse
import csv
import multiprocessing as mp
import os
import subprocess

ROLES = ('主公', '忠臣', '反贼', '内奸')
# 统一评估规范（eval/SPEC.md）的逐座位记录格式，eval/score.py 读取
SEATS_HEADER = ['game', 'seat', 'hero_id', 'hero_name', 'role', 'won', 'timeout']

def run_warmup_8p(ids, meta_map, seed, iterations=2, games_per_iter=2000):
    global HERO_THREAT
    rng = random.Random(seed)
    HERO_THREAT = {gid: 1.0 for gid in ids}
    other8 = ['忠臣', '忠臣', '反贼', '反贼', '反贼', '反贼', '内奸']
    for it in range(1, iterations + 1):
        random.seed(seed + it * 997)
        ws = {gid: [0, 0] for gid in ids}
        for _ in range(games_per_iter):
            smp = random.sample(ids, 8)
            tl = other8[:]
            random.shuffle(tl)
            g = Game(smp, [], meta_map, max_rounds=28, mode='id8', roles=['主公'] + tl)
            w = g.play()
            if w is None:
                # 超时平局：不计入热身胜率
                continue
            for pl in g.players:
                ws[pl.id][1] += 1
                if role_won(pl.role, w):
                    ws[pl.id][0] += 1
        new_th = {}
        for gid in ids:
            wr_it = ws[gid][0] / max(1, ws[gid][1])
            new_th[gid] = round(0.70 * HERO_THREAT[gid] + 0.30 * max(0.65, min(1.55, 0.5 + wr_it * 1.15)), 3)
        HERO_THREAT = new_th
        top3 = sorted(ids, key=lambda x: -HERO_THREAT[x])[:3]
        print(f"Warmup {it}/{iterations} done | Top focus threats: " + ", ".join(f"{meta_map[x]['name']}({HERO_THREAT[x]:.2f})" for x in top3), flush=True)
    return HERO_THREAT

def run_8p_chunk(args):
    chunk_games, chunk_seed, ids, meta_map, threat_map = args[:5]
    seats_path = args[5] if len(args) > 5 else None
    seats_f = None
    if seats_path:
        seats_f = open(seats_path, 'w', encoding='utf-8', newline='')
        seats_w = csv.writer(seats_f)
        seats_w.writerow(SEATS_HEADER)
    global HERO_THREAT
    HERO_THREAT = threat_map
    random.seed(chunk_seed)

    st = {gid: {'w': 0, 'n': 0, 'dmg': 0, 'taken': 0, 'draw': 0, 'rounds': 0, 'mitig': 0, 'kills': 0} for gid in ids}
    srole = {gid: {r: [0, 0] for r in ROLES} for gid in ids}
    dist8 = {'主忠': 0, '反贼': 0, '内奸': 0, '其他': 0, '超时': 0}
    other8 = ['忠臣', '忠臣', '反贼', '反贼', '反贼', '反贼', '内奸']

    for gi in range(chunk_games):
        sample = random.sample(ids, 8)
        tail = other8[:]
        random.shuffle(tail)
        roles = ['主公'] + tail
        game = Game(sample, [], meta_map, max_rounds=28, mode='id8', roles=roles)
        w = game.play()
        if seats_f:
            gid_str = f'{chunk_seed}-{gi}'
            for pl in game.players:
                seats_w.writerow([gid_str, pl.seat, pl.id, pl.name, pl.role,
                                  0 if w is None else int(role_won(pl.role, w)), int(w is None)])
        if w is None:
            # 超时平局：不计胜负、不计出场与身份分母（meta 单独报告超时局数）
            dist8['超时'] += 1
            continue
        if w in dist8:
            dist8[w] += 1
        else:
            dist8['其他'] += 1
        for pl in game.players:
            won = role_won(pl.role, w)
            d = st[pl.id]
            d['n'] += 1
            if won:
                d['w'] += 1
            d['dmg'] += pl.dmg_dealt
            d['taken'] += pl.dmg_taken
            d['draw'] += pl.cards_drawn
            d['rounds'] += pl.turns
            d['mitig'] += pl.mitigated
            d['kills'] += pl.kills
            srole[pl.id][pl.role][1] += 1
            if won:
                srole[pl.id][pl.role][0] += 1
    if seats_f:
        seats_f.close()
    return st, srole, dist8

def seats_meta_path(seats_path):
    """seats_sgs.csv → seats_sgs.meta.json"""
    root, _ = os.path.splitext(seats_path)
    return root + '.meta.json'

def tier_from_delta(delta):
    if delta >= 12.0:
        return 'T0'
    if delta >= 5.0:
        return 'T1'
    if delta <= -5.0:
        return 'T3'
    return 'T2'

def get_git_commit():
    try:
        return subprocess.check_output(['git', 'rev-parse', '--short', 'HEAD'], cwd=os.path.dirname(os.path.abspath(__file__)), text=True).strip()
    except Exception:
        return 'unknown'

def get_git_dirty():
    """返回 (dirty, dirty_files)。生成产物 mc_results_* 不计入 dirty。"""
    try:
        out = subprocess.check_output(
            ['git', 'status', '--porcelain', '--untracked-files=no'],
            cwd=os.path.dirname(os.path.abspath(__file__)), text=True)
    except Exception:
        return None, []
    files = []
    for line in out.splitlines():
        path = line[3:].strip()
        if path.startswith('mc_results_'):
            continue
        files.append(path)
    return bool(files), files

def main():
    parser = argparse.ArgumentParser(description='SgsEval Pro - 8p Identity Monte Carlo Simulator (Issue #1 unified metric)')
    parser.add_argument('--generals', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'generals_60.json'))
    parser.add_argument('--games', type=int, default=30000, help='Total 8p games (>= 24000; 60 将默认 30000 以保证每将出场≥3000)')
    parser.add_argument('--seed', type=int, default=20261231, help='Master random seed')
    parser.add_argument('--workers', type=int, default=max(1, min(8, os.cpu_count() or 1)))
    parser.add_argument('--warmup-iters', type=int, default=2)
    parser.add_argument('--warmup-games', type=int, default=2000)
    parser.add_argument('--threat-mode', choices=('fixed', 'equilibrium'), default='fixed',
                        help='威胁表模式：fixed=全员 1.0（主指标）；equilibrium=热身自博弈威胁表（参考）')
    parser.add_argument('--threat-json', default=None,
                        help='可选：equilibrium 模式下读取/写入固定威胁表的路径，便于复测沿用同一份威胁表')
    parser.add_argument('--out-json', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mc_results_8p.json'))
    parser.add_argument('--out-csv', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mc_results_8p.csv'))
    parser.add_argument('--out-seats', default=None,
                        help='另存逐座位记录 CSV（eval/SPEC.md 格式）和同名 .meta.json 元数据，供 eval/score.py 统一计分')
    parser.add_argument('--shard-threat', default=None, help=argparse.SUPPRESS)
    parser.add_argument('--shard-out', default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    t0 = time.time()
    with open(args.generals, 'r', encoding='utf-8') as f:
        generals = json.load(f)
    meta_map = {g['id']: g for g in generals}
    ids = sorted(meta_map.keys())
    commit = get_git_commit()
    dirty, dirty_files = get_git_dirty()

    if args.shard_threat and args.shard_out:
        with open(args.shard_threat, 'r', encoding='utf-8') as tf:
            threat_map = json.load(tf)
        st, srole, dist8 = run_8p_chunk((args.games, args.seed, ids, meta_map, threat_map, args.out_seats))
        with open(args.shard_out, 'w', encoding='utf-8') as sf:
            json.dump({'st': st, 'srole': srole, 'dist8': dist8}, sf, ensure_ascii=False)
        return
    print(f"Starting 8p Identity MC: {args.games} games | {len(ids)} generals | seed={args.seed} | workers={args.workers} | commit={commit} | threatMode={args.threat_mode}", flush=True)
    if args.threat_mode == 'fixed':
        threat_map = {gid: 1.0 for gid in ids}
    else:
        if args.threat_json and os.path.exists(args.threat_json):
            with open(args.threat_json, 'r', encoding='utf-8') as tf:
                threat_map = json.load(tf)
            print(f"Loaded threat map from {args.threat_json}", flush=True)
        else:
            threat_map = run_warmup_8p(ids, meta_map, args.seed, iterations=args.warmup_iters, games_per_iter=args.warmup_games)
            if args.threat_json:
                with open(args.threat_json, 'w', encoding='utf-8') as tf:
                    json.dump(threat_map, tf, ensure_ascii=False)

    # Split games deterministically across workers
    base = args.games // args.workers
    rem = args.games % args.workers
    tasks = []
    for i in range(args.workers):
        cg = base + (1 if i < rem else 0)
        if cg > 0:
            tasks.append((cg, args.seed + 100003 * (i + 1), ids, meta_map, threat_map))

    t1 = time.time()
    seat_paths = []
    if args.workers == 1:
        if args.out_seats:
            seat_paths.append(args.out_seats + '.part0')
        parts = [run_8p_chunk(tasks[0] + ((seat_paths[0],) if seat_paths else ()))]
    elif getattr(args, 'shard_out', None):
        parts = [run_8p_chunk(tasks[0])]
    else:
        import sys, tempfile
        parts = []
        with tempfile.TemporaryDirectory(prefix='mc8p_') as td:
            threat_path = os.path.join(td, 'threat.json')
            with open(threat_path, 'w', encoding='utf-8') as tf:
                json.dump(threat_map, tf, ensure_ascii=False)
            procs = []
            out_paths = []
            for idx, (cg, cseed, _, _, _) in enumerate(tasks):
                op = os.path.join(td, f'shard_{idx}.json')
                out_paths.append(op)
                cmd = [
                    sys.executable, os.path.abspath(__file__),
                    '--generals', args.generals,
                    '--games', str(cg),
                    '--seed', str(cseed),
                    '--workers', '1',
                    '--shard-threat', threat_path,
                    '--shard-out', op,
                ]
                if args.out_seats:
                    sp = args.out_seats + f'.part{idx}'
                    seat_paths.append(sp)
                    cmd += ['--out-seats', sp]
                procs.append(subprocess.Popen(cmd))
            for idx, proc in enumerate(procs):
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f'Worker shard {idx} failed with exit code {rc}')
            for op in out_paths:
                with open(op, 'r', encoding='utf-8') as sf:
                    d = json.load(sf)
                parts.append((d['st'], d['srole'], d['dist8']))
    if args.out_seats:
        with open(args.out_seats, 'w', encoding='utf-8', newline='') as out:
            for k, sp in enumerate(seat_paths):
                with open(sp, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
                out.writelines(lines if k == 0 else lines[1:])
                os.remove(sp)
    t2 = time.time()

    s8 = {gid: {'w': 0, 'n': 0, 'dmg': 0, 'taken': 0, 'draw': 0, 'rounds': 0, 'mitig': 0, 'kills': 0} for gid in ids}
    srole = {gid: {r: [0, 0] for r in ROLES} for gid in ids}
    dist8 = {'主忠': 0, '反贼': 0, '内奸': 0, '其他': 0, '超时': 0}

    for st_p, sr_p, d_p in parts:
        for k in dist8:
            dist8[k] += d_p[k]
        for gid in ids:
            for m in ('w', 'n', 'dmg', 'taken', 'draw', 'rounds', 'mitig', 'kills'):
                s8[gid][m] += st_p[gid][m]
            for r in ROLES:
                srole[gid][r][0] += sr_p[gid][r][0]
                srole[gid][r][1] += sr_p[gid][r][1]

    # Global role baseline win rates p_r
    role_totals = {r: [0, 0] for r in ROLES}
    for gid in ids:
        for r in ROLES:
            role_totals[r][0] += srole[gid][r][0]
            role_totals[r][1] += srole[gid][r][1]
    role_base = {r: (role_totals[r][0] / role_totals[r][1] if role_totals[r][1] else 0.0) for r in ROLES}
    overall_base = sum(s8[g]['w'] for g in ids) / sum(s8[g]['n'] for g in ids) * 100.0

    results = {}
    csv_rows = []
    for gid in ids:
        a = s8[gid]
        n_tot = a['n']
        # 原始胜率用纯胜率（胜场/出场），与 eval/score.py 的 rawWr 一致；区间仍用 Wilson 半宽
        raw_wr = round(a['w'] / n_tot * 100, 2) if n_tot else 0.0
        _, raw_ci = wilson_ci(a['w'], n_tot)

        # Identity-adjusted win-rate diff Delta (percentage points)
        delta_sum = 0.0
        var_sum = 0.0
        role_wr = {}
        role_delta = {}
        role_n = {}
        role_w = {}
        for r in ROLES:
            rw, rn = srole[gid][r]
            role_n[r] = rn
            role_w[r] = rw
            pr = (rw / rn) if rn > 0 else role_base[r]
            role_wr[r] = round(pr * 100.0, 2)
            dr = (pr - role_base[r]) * 100.0
            role_delta[r] = round(dr, 2)
            if rn > 0:
                delta_sum += rn * (pr - role_base[r])
                p_hat = rw / rn
                var_sum += ((rn / n_tot) ** 2) * (p_hat * (1.0 - p_hat) / rn)
        delta = round((delta_sum / n_tot) * 100.0, 2) if n_tot > 0 else 0.0
        ci95_delta = round(1.96 * math.sqrt(var_sum) * 100.0, 2)
        tier = tier_from_delta(delta)

        results[gid] = {
            'id': gid,
            'name': meta_map[gid]['name'],
            'faction': meta_map[gid]['faction'],
            'hp': meta_map[gid]['hp'],
            'n8p': n_tot,
            'w8p': a['w'],
            'wr8p': raw_wr,
            'ci8p': raw_ci,
            'delta8p': delta,
            'ci95Delta': ci95_delta,
            'tier': tier,
            'roleWR': role_wr,
            'roleDelta': role_delta,
            'roleN': role_n,
            'roleW': role_w,
            'avgDmg': round(a['dmg'] / n_tot, 2),
            'avgTaken': round(a['taken'] / n_tot, 2),
            'avgDraw': round(a['draw'] / n_tot, 2),
            'avgRounds': round(a['rounds'] / n_tot, 2),
            'avgMitig': round(a['mitig'] / n_tot, 2),
            'killRate': round(a['kills'] / n_tot * 100.0, 1),
        }
        csv_rows.append({
            'id': gid,
            'name': meta_map[gid]['name'],
            'faction': meta_map[gid]['faction'],
            'hp': meta_map[gid]['hp'],
            'appearances_8p': n_tot,
            'wins_8p': a['w'],
            'raw_wr_8p': raw_wr,
            'delta_8p': delta,
            'ci95_delta_8p': ci95_delta,
            'tier': tier,
            'n_lord': role_n['主公'], 'w_lord': role_w['主公'], 'delta_lord': role_delta['主公'],
            'n_loyal': role_n['忠臣'], 'w_loyal': role_w['忠臣'], 'delta_loyal': role_delta['忠臣'],
            'n_rebel': role_n['反贼'], 'w_rebel': role_w['反贼'], 'delta_rebel': role_delta['反贼'],
            'n_spy': role_n['内奸'], 'w_spy': role_w['内奸'], 'delta_spy': role_delta['内奸'],
            'avg_dmg_8p': results[gid]['avgDmg'],
            'avg_taken_8p': results[gid]['avgTaken'],
            'avg_draw_8p': results[gid]['avgDraw'],
            'avg_rounds_8p': results[gid]['avgRounds'],
            'kill_rate_8p': results[gid]['killRate'],
        })

    ranked = sorted(results.values(), key=lambda x: (-x['delta8p'], -x['wr8p']))
    for rk, item in enumerate(ranked, 1):
        item['rank8p'] = rk

    csv_rows.sort(key=lambda r: (-r['delta_8p'], -r['raw_wr_8p']))
    fieldnames = list(csv_rows[0].keys())
    with open(args.out_csv, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    out = {
        'meta': {
            'mode': '8p_identity',
            'draft': 0,
            'n8p': args.games,
            'generalsCount': len(ids),
            'minAppearances': min(s8[g]['n'] for g in ids),
            'maxAppearances': max(s8[g]['n'] for g in ids),
            'avgAppearances': round(sum(s8[g]['n'] for g in ids) / len(ids), 1),
            'seed': args.seed,
            'workers': args.workers,
            'threatMode': args.threat_mode,
            'threatMap': {k: round(v, 3) for k, v in threat_map.items()},
            'warmupIters': args.warmup_iters if args.threat_mode == 'equilibrium' else 0,
            'warmupGamesPerIter': args.warmup_games if args.threat_mode == 'equilibrium' else 0,
            'commit': commit,
            'dirty': dirty,
            'dirtyFiles': dirty_files,
            'base8p': round(overall_base, 2),
            'roleBase8p': {r: round(role_base[r] * 100.0, 2) for r in ROLES},
            'dist8p': dist8,
            'timeoutGames': dist8.get('超时', 0),
            'timeoutRate': round(dist8.get('超时', 0) / max(1, args.games), 4),
            'decidedGames': args.games - dist8.get('超时', 0),
            'elapsedSec': round(t2 - t0, 1),
            'simSec': round(t2 - t1, 1),
            'ai': 'Greedy EV-maximizing planner; threatMode=fixed(all 1.0) or equilibrium(2-round warmup)',
            'formula': 'Δ = Σ_r n_r × (角色在身份 r 的胜率 − 身份 r 平均胜率) / Σ_r n_r（百分点）',
            'tiers': {'T0': 'Δ ≥ +12', 'T1': '+5 ≤ Δ < +12', 'T2': '-5 < Δ < +5', 'T3': 'Δ ≤ -5'},
        },
        'results': results,
    }
    with open(args.out_json, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    if args.out_seats:
        # 与逐座位记录配套的元数据（eval/SPEC.md 第 3 节），供 eval/score.py --meta 使用
        seats_meta = {
            'engine': 'sgs-diy-eval mc_sim.py', 'commit': commit, 'dirty': dirty, 'seed': args.seed,
            'players': 8, 'draft': 0, 'games': args.games, 'workers': args.workers,
            'threatMode': args.threat_mode, 'maxRounds': 28,
        }
        with open(seats_meta_path(args.out_seats), 'w', encoding='utf-8') as f:
            json.dump(seats_meta, f, ensure_ascii=False, indent=1)

    print(f"\nFinished {args.games} 8p games in {t2 - t0:.1f}s (sim {t2 - t1:.1f}s)")
    print(f"Faction dist: {dist8}")
    print(f"Role baselines (%): " + ", ".join(f"{r}={role_base[r]*100:.2f}%" for r in ROLES))
    print(f"Appearances/hero: min={out['meta']['minAppearances']} avg={out['meta']['avgAppearances']} max={out['meta']['maxAppearances']}")
    print("\n=== TOP 10 (8p Δ) ===")
    for r in ranked[:10]:
        print(f"  #{r['rank8p']:2d} {r['name']:4s} [{r['tier']}] Δ={r['delta8p']:+6.2f}±{r['ci95Delta']:.2f} | raw={r['wr8p']:5.2f}% | n={r['n8p']} | 主{r['roleDelta']['主公']:+.1f} 忠{r['roleDelta']['忠臣']:+.1f} 反{r['roleDelta']['反贼']:+.1f} 内{r['roleDelta']['内奸']:+.1f}")
    print("\n=== BOTTOM 8 (8p Δ) ===")
    for r in ranked[-8:]:
        print(f"  #{r['rank8p']:2d} {r['name']:4s} [{r['tier']}] Δ={r['delta8p']:+6.2f}±{r['ci95Delta']:.2f} | raw={r['wr8p']:5.2f}% | n={r['n8p']} | 主{r['roleDelta']['主公']:+.1f} 忠{r['roleDelta']['忠臣']:+.1f} 反{r['roleDelta']['反贼']:+.1f} 内{r['roleDelta']['内奸']:+.1f}")

if __name__ == '__main__':
    main()
