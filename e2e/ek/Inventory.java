package dev.aivillages.core.kernel;

import com.google.gson.Gson;
import java.util.ArrayList;
import java.util.Map;

/** Read the installed classpath without opening a world or requesting execution. */
public final class Inventory {
    public static void main(String[] args) {
        var rows = new ArrayList<Map<String, Object>>();
        for (var op : GatewayPrimitives.Operation.values())
            rows.add(row("gateway", op.signature()));
        for (var mode : LogisticsInvocation.Mode.values())
            rows.add(row("native-logistics", GatewayPrimitives.logistics(mode)));
        System.out.println(new Gson().toJson(rows));
    }

    private static Map<String, Object> row(String origin, Contracts.PrimitiveSignature s) {
        return Map.of("origin", origin, "id", s.id(), "version", s.version(), "fingerprint", s.fingerprint(),
                "arguments", s.parameters(), "result", s.resultType(),
                "effects", s.effects().stream().map(Enum::name).sorted().toList());
    }
}
