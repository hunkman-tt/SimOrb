FROM scratch
ADD el7.tar.gz /
COPY rpms/ /packages/
COPY unpack.sh /unpack.sh
RUN ["/bin/bash", "/unpack.sh"]
WORKDIR /work
CMD ["/bin/bash", "/repo/scripts/linux/package.sh"]
