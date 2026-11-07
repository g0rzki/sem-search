package dev.semsearch.gateway;

import java.util.Map;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@SpringBootApplication
@RestController
public class GatewayApplication {

    public static void main(String[] args) {
        SpringApplication.run(GatewayApplication.class, args);
    }

    // Health of the gateway process itself; it does not check the services behind it.
    @GetMapping("/health")
    public Map<String, String> health() {
        return Map.of("status", "ok", "service", "api-gateway");
    }
}
