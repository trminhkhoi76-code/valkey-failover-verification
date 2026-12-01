package lab;

import java.time.Duration;
import java.time.Instant;
import java.util.UUID;
import org.redisson.Redisson;
import org.redisson.api.RBucket;
import org.redisson.api.RedissonClient;
import org.redisson.codec.JsonJacksonCodec;
import org.redisson.config.Config;
import org.redisson.config.SingleServerConfig;

public final class Probe {
    static void log(String format, Object... args) {
        System.out.printf("%s %s%n", Instant.now(), String.format(format, args));
    }

    static Config configuration(String address, boolean before) {
        Config config = new Config();
        SingleServerConfig server = config.useSingleServer()
            .setAddress(address)
            .setIdleConnectionTimeout(10000)
            .setConnectionPoolSize(200)
            .setDatabase(0);
        if (before) {
            server.setPingConnectionInterval(1000)
                .setConnectTimeout(10000).setTimeout(3000)
                .setRetryAttempts(3).setRetryInterval(1500)
                .setSubscriptionsPerConnection(5)
                .setSubscriptionConnectionMinimumIdleSize(1)
                .setSubscriptionConnectionPoolSize(50)
                .setConnectionMinimumIdleSize(10)
                .setDnsMonitoringInterval(-1);
        } else {
            server.setPingConnectionInterval(30000)
                .setConnectTimeout(3000).setTimeout(1500)
                .setRetryAttempts(1).setRetryInterval(500)
                .setConnectionMinimumIdleSize(50)
                .setDnsMonitoringInterval(5000);
        }
        // Keep serialization and subscription defaults comparable; test connection changes.
        config.setCodec(new JsonJacksonCodec());
        config.setThreads(4).setNettyThreads(4);
        return config;
    }

    public static void main(String[] args) throws InterruptedException {
        if (args.length != 2 || !args[0].matches("(before|after)-(nlb|direct)")) {
            throw new IllegalArgumentException("Usage: Probe before-nlb|after-nlb|before-direct|after-direct redis://host:6379");
        }
        String variant = args[0];
        String id = UUID.randomUUID().toString();
        long pid = ProcessHandle.current().pid();
        long started = System.nanoTime();
        Config config = configuration(args[1], variant.startsWith("before"));
        // Log runtime settings before constructing the one and only client.
        log("START variant=%s client_id=%s pid=%d address=%s config=%s",
            variant, id, pid, args[1], config.getCodec().getClass().getSimpleName());
        log("CONFIG variant=%s dns_ms=%d ping_ms=%d connect_ms=%d timeout_ms=%d retry_attempts=%d retry_ms=%d min_idle=%d",
            variant, config.useSingleServer().getDnsMonitoringInterval(),
            config.useSingleServer().getPingConnectionInterval(),
            config.useSingleServer().getConnectTimeout(), config.useSingleServer().getTimeout(),
            config.useSingleServer().getRetryAttempts(), config.useSingleServer().getRetryInterval(),
            config.useSingleServer().getConnectionMinimumIdleSize());
        RedissonClient client = Redisson.create(config);
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            log("STOP variant=%s client_id=%s pid=%d", variant, id, pid);
            client.shutdown();
        }));
        RBucket<String> bucket = client.getBucket("failover-lab:" + variant + ":" + id);
        long seq = 0;
        int streak = 0;
        while (!Thread.currentThread().isInterrupted()) {
            long begin = System.nanoTime();
            String value = id + ":" + (++seq);
            try {
                bucket.set(value, Duration.ofMinutes(10));
                String observed = bucket.get();
                if (!value.equals(observed)) throw new IllegalStateException("GET mismatch");
                streak++;
                log("RESULT variant=%s client_id=%s pid=%d seq=%d status=OK streak=%d latency_ms=%d uptime_ms=%d",
                    variant, id, pid, seq, streak, (System.nanoTime()-begin)/1000000, (System.nanoTime()-started)/1000000);
            } catch (Exception e) {
                streak = 0;
                log("RESULT variant=%s client_id=%s pid=%d seq=%d status=FAIL latency_ms=%d uptime_ms=%d error=%s",
                    variant, id, pid, seq, (System.nanoTime()-begin)/1000000, (System.nanoTime()-started)/1000000,
                    e.toString().replaceAll("[\\r\\n]", " "));
            }
            Thread.sleep(1000);
        }
    }
}
