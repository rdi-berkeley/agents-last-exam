import math
import re
from collections import defaultdict
from fractions import Fraction


ELEMENTS = frozenset(
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni "
    "Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe "
    "Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au "
    "Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr "
    "Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og".split()
)
TOKEN = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)|(\()|(\))(\d*\.?\d*)")
PREFIX = re.compile(r"^[^-\s]+-(?=[A-Z(])")


def reduced_key(amounts):
    denominator = math.lcm(*(amount.denominator for amount in amounts.values()))
    integers = {element: int(amount * denominator) for element, amount in amounts.items()}
    divisor = math.gcd(*integers.values())
    return tuple(sorted((element, amount // divisor) for element, amount in integers.items()))


def formula_keys(value):
    fields = value.strip().split()
    if not fields:
        return frozenset()
    formula = PREFIX.sub("", fields[0], count=1)
    stack = [defaultdict(Fraction)]
    position = 0
    try:
        while position < len(formula):
            token = TOKEN.match(formula, position)
            if token is None:
                return frozenset()
            element, coefficient, opening, closing, multiplier = token.groups()
            if element:
                amount = Fraction(coefficient) if coefficient else Fraction(1)
                if element not in ELEMENTS or amount <= 0:
                    return frozenset()
                stack[-1][element] += amount
            elif opening:
                stack.append(defaultdict(Fraction))
            elif closing:
                if len(stack) == 1 or not stack[-1]:
                    return frozenset()
                inner = stack.pop()
                amount = Fraction(multiplier) if multiplier else Fraction(1)
                if amount <= 0:
                    return frozenset()
                for element, count in inner.items():
                    stack[-1][element] += count * amount
            position = token.end()
        if len(stack) != 1 or not stack[0]:
            return frozenset()
        return frozenset({reduced_key(stack[0])})
    except (ValueError, ZeroDivisionError):
        return frozenset()
