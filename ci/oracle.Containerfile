# litter's oracle image: GNU which 2.26, debianutils 5.24's which, and util-linux 2.42.4's getopt
# and flock, each built from its release tarball by configure and make only. Nothing comes from a
# package archive. The base is buildpack-deps:noble (Ubuntu 24.04 with gcc, make, libc6-dev and
# python3) pinned by its index digest, which Docker Hub, ECR Public and Google's mirror serve alike;
# the three tarballs are build inputs checked by digest twice (litter-oracle.toml). ci/oracle-image
# builds it with the network off, so a step that tried to fetch anything would fail by name.
ARG BASE=docker.io/library/buildpack-deps:noble@sha256:2dbc0876e35c0a654cd04173009caf54e604e45d7e2f1433c3830706f1496149
FROM ${BASE}
COPY inputs/ /opt/litter-oracle/src/
COPY build-oracles /opt/litter-oracle/build-oracles
RUN sh /opt/litter-oracle/build-oracles prepare
USER ubuntu
RUN sh /opt/litter-oracle/build-oracles build
USER root
RUN sh /opt/litter-oracle/build-oracles install
ENV LC_ALL=C
WORKDIR /work
