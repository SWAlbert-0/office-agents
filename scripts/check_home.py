"""Check both workspaces in temporary Chrome profiles without calling a model."""

from unittest.mock import patch

from check_editor import run

from office_flow.gateway import HandoffError

if __name__ == '__main__':
    for team in (False, True):
        # Keep real task submission, ownership and history. Stop before the first model request.
        with patch('office_api.main.run_task', side_effect=HandoffError()) as runner:
            run('home', team=team)
            assert runner.call_count == 2, runner.call_count
