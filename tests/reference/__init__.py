"""What a tree does, written twice more: the reference the property tests check against.

- :mod:`tests.reference.interpreter` runs a tree of the nodes the walk draws
  exactly, in one tick, and follows the action graph with the same answers
  (ADR 0007).
- :mod:`tests.reference.machine` runs a tree tick by tick: loops, reactive
  nodes, parallel regions and actions that take time, with a follower that
  moves through the graph as the run goes (ADR 0021).
- :mod:`tests.reference.strategies` and :mod:`tests.reference.hard_strategies`
  generate the trees, and the worlds, each of them is run on.

These are plain modules: no test lives here. Keep them small and obviously
correct; they are the definition of "what the tree does".
"""
