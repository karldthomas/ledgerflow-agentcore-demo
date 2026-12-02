"""Helpers shared by the CloudFormation deployment and validation commands.

The normal deployment flow starts at ``deploy-all.sh`` and
``cloudformation/orchestrate.py``.  The stack planner in ``cloudformation/deploy.py``
uses the helpers in this package to validate each stack's contract and resolve
its configuration before ``cloudformation/sam_deploy.py`` invokes AWS SAM.
"""
