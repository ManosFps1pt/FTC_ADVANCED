package org.firstinspires.ftc.teamcode;

import com.pedropathing.follower.Follower;
import com.pedropathing.follower.FollowerLog;

import java.util.Collection;
import java.util.Map;

import io.github.manosfps1pt.ftclogger.StructuredRobotDataClient;

/**
 * Captures PedroPathing {@link FollowerLog} debug strings and structured maps
 * into {@link StructuredRobotDataClient} signals every loop.
 *
 * <p>Usage in an OpMode:</p>
 * <pre>{@code
 * PedroFollowerLogger pedroLogger = PedroFollowerLogger.attach(dataClient, follower);
 * // inside loop():
 * Map<String, Object> snapshot = dataClient.createDataSnapshot();
 * pedroLogger.capture(snapshot);
 * dataClient.publishLoop(snapshot, gamepad1, gamepad2);
 * }</pre>
 */
public final class PedroFollowerLogger {
    public static final String DEVICE_ID = "pedro.follower";
    public static final String SUMMARY_SIGNAL_ID = DEVICE_ID + ".summary";
    public static final String FOLLOW_STATE_SIGNAL_ID = DEVICE_ID + ".followState";
    public static final String LOCALIZER_SIGNAL_ID = DEVICE_ID + ".localizer";
    public static final String DRIVETRAIN_SIGNAL_ID = DEVICE_ID + ".drivetrain";
    public static final String ALGORITHM_SIGNAL_ID = DEVICE_ID + ".algorithm";
    public static final String MODE_SIGNAL_ID = DEVICE_ID + ".mode";
    public static final String BUSY_SIGNAL_ID = DEVICE_ID + ".busy";

    private final Follower follower;
    private volatile FollowerLog latestLog;

    private PedroFollowerLogger(Follower follower) {
        this.follower = follower;
        if (follower != null) {
            follower.withLogger(log -> this.latestLog = log);
        }
    }

    /**
     * Registers the PedroPathing follower device and debug signals on {@code client},
     * and attaches a {@link FollowerLog} listener to {@code follower}.
     */
    public static PedroFollowerLogger attach(StructuredRobotDataClient client, Follower follower) {
        if (client != null) {
            client.addDevice(DEVICE_ID, "PedroPathing Follower", "navigation", "pedropathing_follower")
                    .addSignal(SUMMARY_SIGNAL_ID, "Follower Debug Summary", DEVICE_ID,
                            "debug_summary", "text", "string", "diagnostic", 0)
                    .addSignal(FOLLOW_STATE_SIGNAL_ID, "Follower Follow State", DEVICE_ID,
                            "follow_state", "json", "string", "diagnostic", 0)
                    .addSignal(LOCALIZER_SIGNAL_ID, "Follower Localizer", DEVICE_ID,
                            "localizer_debug", "json", "string", "diagnostic", 0)
                    .addSignal(DRIVETRAIN_SIGNAL_ID, "Follower Drivetrain", DEVICE_ID,
                            "drivetrain_debug", "json", "string", "diagnostic", 0)
                    .addSignal(ALGORITHM_SIGNAL_ID, "Follower Algorithm", DEVICE_ID,
                            "algorithm_debug", "json", "string", "diagnostic", 0)
                    .addSignal(MODE_SIGNAL_ID, "Follower Mode", DEVICE_ID,
                            "mode", "enum", "string", "status", 0)
                    .addSignal(BUSY_SIGNAL_ID, "Follower Busy", DEVICE_ID,
                            "busy", "bool", "boolean", "status", 0);
        }
        return new PedroFollowerLogger(follower);
    }

    /**
     * Captures the latest {@link FollowerLog} (or creates one from {@code follower} if needed)
     * into {@code snapshot}.
     */
    public void capture(Map<String, Object> snapshot) {
        if (snapshot == null || follower == null) {
            return;
        }
        FollowerLog log = latestLog;
        if (log == null) {
            follower.createDebug();
            log = follower.debug();
        }
        latestLog = null;

        Follower.Mode mode = follower.mode();
        snapshot.put(MODE_SIGNAL_ID, mode != null ? mode.name() : "UNKNOWN");
        snapshot.put(BUSY_SIGNAL_ID, follower.isBusy());

        if (log != null) {
            snapshot.put(SUMMARY_SIGNAL_ID, String.valueOf(log.toString()));
            snapshot.put(FOLLOW_STATE_SIGNAL_ID, toJson(log.followState()));
            snapshot.put(LOCALIZER_SIGNAL_ID, toJson(log.localizer()));
            snapshot.put(DRIVETRAIN_SIGNAL_ID, toJson(log.drivetrain()));
            snapshot.put(ALGORITHM_SIGNAL_ID, toJson(log.algorithm()));
        }
    }

    private static String toJson(Object value) {
        StringBuilder sb = new StringBuilder(128);
        appendJson(sb, value);
        return sb.toString();
    }

    private static void appendJson(StringBuilder sb, Object value) {
        if (value == null) {
            sb.append("null");
        } else if (value instanceof Boolean || value instanceof Number) {
            if (value instanceof Double && !Double.isFinite((Double) value)) {
                sb.append("null");
            } else if (value instanceof Float && !Float.isFinite((Float) value)) {
                sb.append("null");
            } else {
                sb.append(value);
            }
        } else if (value instanceof Map<?, ?>) {
            sb.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                appendJsonString(sb, String.valueOf(entry.getKey()));
                sb.append(':');
                appendJson(sb, entry.getValue());
            }
            sb.append('}');
        } else if (value instanceof Collection<?>) {
            sb.append('[');
            boolean first = true;
            for (Object item : (Collection<?>) value) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                appendJson(sb, item);
            }
            sb.append(']');
        } else {
            appendJsonString(sb, String.valueOf(value));
        }
    }

    private static void appendJsonString(StringBuilder sb, String s) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\b': sb.append("\\b"); break;
                case '\f': sb.append("\\f"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        sb.append('"');
    }
}
