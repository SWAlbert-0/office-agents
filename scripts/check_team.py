"""Exercise browser sign-in, concurrent editing, assignment and review without any model calls."""

from check_editor import run


def reject_model(*args):
    raise AssertionError('This workflow must stay local')


if __name__ == '__main__':
    run('team', reject_model, team=True)
