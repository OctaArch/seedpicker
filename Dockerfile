FROM python:3.12-alpine
LABEL org.opencontainers.image.source=https://github.com/OctaArch/seedpicker
LABEL org.opencontainers.image.description="Picks sensible copies for Radarr and Sonarr, swaps stuck downloads and keeps looking for what is missing."
WORKDIR /app
COPY picker.py arr_settings.py page.html site.webmanifest favicon.ico apple-touch-icon.png icon-192.png icon-512.png ./
# the newest security fixes, and no installer that nothing here uses
RUN apk upgrade --no-cache && pip uninstall -qy pip && install -d -o 1000 -g 1000 /data
USER 1000
VOLUME /data
EXPOSE 8080
CMD ["python", "-u", "picker.py"]
