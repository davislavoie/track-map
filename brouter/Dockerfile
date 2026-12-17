# BRouter (https://github.com/abrensch/brouter, MIT): trail and road routing for the Plan tab.
# The official release, checked against its published SHA-256, on a small Java image. Segments are mounted at run time.
FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70 AS unpack
ADD --checksum=sha256:023fec3ba997758e8cd7ab9e1bae52e962af3f00b57683e3de86b84ffad01532 \
    https://github.com/abrensch/brouter/releases/download/v1.7.10/brouter-1.7.10.zip /tmp/brouter.zip
RUN mkdir -p /srv/profiles && cd /tmp && unzip -q brouter.zip \
 && mv brouter-1.7.10/brouter-1.7.10-all.jar /srv/brouter.jar \
 && cd brouter-1.7.10/profiles2 && mv lookups.dat fastbike.brf gravel.brf mtb.brf /srv/profiles/

FROM eclipse-temurin:21-jre-alpine@sha256:5d7689f47d670aca766b9503a70bccc2d73b4eb9221ae8f714ae958313c4ce70
COPY --from=unpack /srv /srv
COPY profiles/ /srv/profiles/
USER 65532:65532
EXPOSE 17777
HEALTHCHECK --interval=60s --timeout=5s CMD wget -qO /dev/null http://127.0.0.1:17777/robots.txt
# arguments: segments, profiles, uploaded profiles (a folder that doesn't exist: uploads are off), port, threads
CMD ["java", "-Xmx384m", "-XX:+UseSerialGC", "-DmaxRunningTime=20", "-cp", "/srv/brouter.jar", \
     "btools.server.RouteServer", "/segments4", "/srv/profiles", "/nonexistent", "17777", "4", "0.0.0.0"]
