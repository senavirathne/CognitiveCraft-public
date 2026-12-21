package dev.aivillages.core.kernel;

import org.junit.jupiter.api.Test;

class GatewayJUnitTest {
    @Test void contestedHandover() { GatewayChecks.contestedHandover(); }
    @Test void replacedDuringTravel() { GatewayChecks.replacedDuringTravel(); }
    @Test void survivalGatewayMatrix() { GatewayChecks.main(new String[0]); }
}
