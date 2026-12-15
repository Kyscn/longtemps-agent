"""Independent restricted-growth-string oracle, including inconsistent contractions."""
import random
import unittest
from dataclasses import fields,replace

from persona_memory.ledger.inventory_solver import CompletenessCertificate, IdentityResolver


def partitions(n, prefix=(0,)):
    if len(prefix)==n:
        yield prefix
    else:
        for label in range(max(prefix)+2):
            yield from partitions(n,prefix+(label,))


def oracle(n,eq,neq):
    values = [1+max(p) for p in partitions(n)
              if all(p[i]==p[j] for i,j in eq) and all(p[i]!=p[j] for i,j in neq)]
    return (min(values),max(values)) if values else None


class Graphs(unittest.TestCase):
    def test_partition_oracle(self):
        rng = random.Random(73051)
        for n in range(1,8):
            for _ in range(100):
                eq,neq = [],[]
                for i in range(n):
                    for j in range(i):
                        draw = rng.randrange(10)
                        if draw<2:
                            eq.append((i,j))
                        elif draw<6:
                            neq.append((i,j))
                expected = oracle(n,eq,neq)
                actual = IdentityResolver.solve(n,eq,neq)
                self.assertEqual(expected is None,actual.conflict,(n,eq,neq))
                self.assertEqual(expected or (0,0),actual.bounds,(n,eq,neq))
                self.assertEqual(actual.complete,expected is not None)

    def test_nontransitive_and_odd_cycle(self):
        self.assertEqual((2,3),IdentityResolver.solve(3,different=[(0,2)]).bounds)
        edges = [(i,(i+1)%5) for i in range(5)]
        self.assertEqual((3,5),IdentityResolver.solve(5,different=edges).bounds)
        self.assertTrue(IdentityResolver.solve(3,[(0,1),(1,2)],[(0,2)]).conflict)

    def test_conservative_large_component(self):
        result = IdentityResolver.solve(17,different=[(0,2),(0,1),(1,2)])
        self.assertFalse(result.complete)
        self.assertEqual(result.bounds,(3,17))

    def test_certificate_independence(self):
        cert = CompletenessCertificate()
        self.assertEqual(11,len(fields(cert)))
        self.assertEqual("ExactCount",cert.issue((4,4)))
        for f in fields(cert):
            weak = replace(cert,**{f.name:False})
            self.assertEqual("LowerBound",weak.issue((4,4)))
        self.assertEqual("Unresolved",cert.issue((0,0)))
        self.assertEqual("LowerBound",cert.issue((1,2)))
