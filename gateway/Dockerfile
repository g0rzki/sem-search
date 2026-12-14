FROM maven:3.9.11-eclipse-temurin-21 AS build

WORKDIR /build
COPY pom.xml .
RUN mvn -B -DskipTests dependency:go-offline
COPY src ./src
RUN mvn -B -DskipTests package

# The runtime image has only the JRE and the jar, without Maven and the sources.
FROM eclipse-temurin:21-jre

WORKDIR /app
COPY --from=build /build/target/api-gateway.jar /app/api-gateway.jar
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "/app/api-gateway.jar"]
