"""El saldo que se lee de Firefly, con los numeros del 26 de diciembre de 2026."""

import pytest

from finanzas.adaptadores import firefly


@pytest.mark.parametrize(
    ('actual', 'virtual', 'real'),
    [
        ('54019148.34', '60000000.00', -5_980_851.66),  # VISA con el cupo sumado
        ('3920000.00', '3920000.00', 0),  # Rappicard al dia
        ('0', '6450000.00', 0),  # Nu Card, sin un solo movimiento
        ('1155671.00', '0.00', 1_155_671),
        ('-1777175.33', None, -1_777_175.33),
    ],
)
def test_el_cupo_no_es_saldo(actual, virtual, real):
    at = {'current_balance': actual, 'virtual_balance': virtual}
    assert firefly.saldo_de(at) == pytest.approx(real)
