"""Check the writing UI in an isolated application with a deliberate gateway outage."""

from check_editor import run

from office_flow.gateway import HandoffError


def unavailable(*_args, **_kwargs):
    raise HandoffError(category='timeout')


if __name__ == '__main__':
    run('writing', unavailable)
