Vaibify Documentation
=====================

**Vibe boldly. Verify everything.**

AI coding agents can write functioning scientific code in minutes, but
their mistakes can harm a researcher's computer and invite skepticism of
AI-assisted results. Vaibify addresses both concerns. It builds a secure
environment, usually a Docker container, connected to a graphical
dashboard where researchers prompt command-line coding agents, decompose
an analysis into Steps, watch the status of every local and remote file,
inspect figures, and approve each result by hand.

Vaibify also guides a Project up the first three rungs of the PROOF
Ladder, a six-level scale that classifies AI-assisted numerical
experiments by their provenance, reproducibility, openness, oversight,
and falsifiability. The veracity of a scientific result remains the
researcher's responsibility. Vaibify ensures that the digital artifacts
were generated in the correct order, that local files match their remote
copies, and that the results can be reproduced byte for byte.

New users should start with the QuickStart.

.. toctree::
   :maxdepth: 1

   conduct
   quickStart
   install
   vibeCoding
   proofLadder
   aiUse
   environmentsAndProjects
   dashboardMemory
   externalResources
   reproducibility
   agentCouncil
   implementationCouncilCharter
   systemPrompt
   security
   testing
   cli 
   forAgents
   GitHub <https://github.com/RoryBarnes/Vaibify>

Citing vaibify
--------------

If you use vaibify in your research, please cite the paper that
describes it:

   Barnes, R. (2026) "Integrating AI Agents into Scientific Research."
   `arXiv:2611.23334 <https://arxiv.org/abs/2611.23334>`_.
