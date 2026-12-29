PY ?= python3
export PYTHONDONTWRITEBYTECODE = 1
.PHONY: help test e2e discover check-house plan deploy pull

help:         ## this list
	@grep -E '^[a-z0-9-]+: .*##' Makefile | sed 's/:.*##/\t/' | expand -t 14
test:         ## check your data and the tools (seconds, touches nothing)
	@for t in tools/test_*.py; do $(PY) $$t || exit 1; done
e2e:          ## full run in a throwaway Home Assistant (needs docker)
	$(PY) tools/e2e.py
discover:     ## list your lights, speakers, phones and sensors
	$(PY) tools/haas_house.py discover
check-house:  ## every device the config names exists
	$(PY) tools/haas_house.py check
plan: test    ## show what deploy would install
	$(PY) tools/haas_deploy.py --dry-run
deploy: test  ## install into Home Assistant and reload
	$(PY) tools/haas_deploy.py
pull:         ## bring edits made in Home Assistant's editor back here
	$(PY) tools/haas_deploy.py pull
