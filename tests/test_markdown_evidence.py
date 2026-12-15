import pytest
from earn_radar.qualification import _field, parse_reward


def test_markdown_sections_keep_multiline_scope_and_stop_at_heading():
    body = '## Deliverable\nFix Python parser.\nAdd coverage.\n## Acceptance\nTests pass.\n'
    assert _field(body, 'deliverable') == 'Fix Python parser. Add coverage.'
    assert _field(body, 'acceptance') == 'Tests pass.'


def test_exact_bounty_heading_recognizes_reward():
    assert parse_reward('Fix Python\n## Bounty\n$25\n## Scope\nFix parser.') == (25, 'USD', 'fixed', True)


@pytest.mark.parametrize('body', [
    '## Cloud budget\n$25',
    '## Bounty ideas\n$25',
    '## Bounty\n## Scope\n$25',
    '```\n## Bounty\n$25\n```',
])
def test_unrelated_or_empty_heading_does_not_establish_pay(body):
    assert parse_reward(body)[3] is False


@pytest.mark.parametrize('body', [
    '## Bounty\n$25\n$50',
    '## Bounty\n$25\nOnly the winner receives payment.',
    '## Bounty\nUp to $25',
])
def test_markdown_reward_preserves_uncertainty(body):
    assert parse_reward(body)[3] is False


def test_bracketed_bounty_label_is_payment_context_with_body_precedence():
    assert parse_reward('[Bounty: $75] Fix Python')[0:4] == (75, 'USD', 'fixed', True)
    assert parse_reward('[Bounty: $75] Fix Python\nReward: $25')[0] == 25
    assert parse_reward('Example Bounty: $75 Fix Python')[3] is False
