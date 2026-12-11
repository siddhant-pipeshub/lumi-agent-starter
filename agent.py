"""Your agent: write it here, or in any files and language you like.

It receives PipesHub events (a webhook server, or a loop over hack.events()), decides what each one needs, asks
PipesHub's agents with hack.ask(...), and hands code and docs fixes to your coding agent. The README has the events,
the flow and the APIs.
"""
from hackathon import Hackathon

hack = Hackathon()
