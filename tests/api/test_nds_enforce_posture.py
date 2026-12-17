"""Live packaging contract for the captive-bridge enforcement posture (PR #1265).

The terminal pre-auth reject must be family-neutral (``icmpx``) so IPv6 cannot
bypass it when IPv6 is enabled, while the mark rules remain IPv4-qualified
(NoDogSplash only sets IPv4 marks). The shipped fragment and the renderer must
agree; the module's offline contract test checks byte identity, while this live
test checks what actually landed on the router.
"""

import pytest

pytestmark = [pytest.mark.story("O8"), pytest.mark.api, pytest.mark.extended]


def test_nds_enforce_fragment_and_renderer_are_family_neutral(router):
    frag = router.ssh("cat /etc/nftables.d/20-nds-enforce.nft", timeout=20)
    assert "reject with icmpx type port-unreachable" in frag, (
        "installed nds-enforce fragment does not carry the family-neutral terminal reject"
    )
    assert "meta nfproto ipv4 iifname $tg_portal_if oifname != $tg_portal_if" not in frag, (
        "installed fragment still has the IPv4-qualified terminal reject"
    )

    renderer = router.ssh("cat /usr/local/bin/tollgate-nds-preauth-render", timeout=20)
    assert "reject with icmpx type port-unreachable" in renderer, (
        "installed renderer does not emit the family-neutral terminal reject"
    )
    assert "meta nfproto ipv4 iifname $tg_portal_if oifname != $tg_portal_if" not in renderer, (
        "installed renderer still emits the IPv4-qualified terminal reject"
    )
