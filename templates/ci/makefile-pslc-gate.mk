# Opt-in NGPowers Day 1 PSLC Gate targets for Makefile
# Usage: make deploy SERVICE=core-engine ENV=prod PSLC_GATE=1 [PSLC_ALLOW_HIGH_RISK=1]

PSLC_GATE ?= 0
PSLC_ALLOW_HIGH_RISK ?= 0
PSLC_TASK_ID ?=
ENV ?= prod
BASE_REF ?= main

.PHONY: pslc-pre-deploy pslc-post-deploy

pslc-pre-deploy:
	@if [ "$(PSLC_GATE)" = "1" ]; then \
		FLAGS="--service $(SERVICE) --env $(ENV) --base $(BASE_REF) --json"; \
		if [ -n "$(PSLC_TASK_ID)" ]; then FLAGS="$$FLAGS --task $(PSLC_TASK_ID)"; fi; \
		if [ "$(PSLC_ALLOW_HIGH_RISK)" = "1" ]; then FLAGS="$$FLAGS --allow-high-risk"; fi; \
		ngpowers change pre-deploy $$FLAGS; \
	fi

pslc-post-deploy:
	@if [ "$(PSLC_GATE)" = "1" ]; then \
		FLAGS="--service $(SERVICE) --env $(ENV) --json"; \
		if [ -n "$(PSLC_TASK_ID)" ]; then FLAGS="$$FLAGS --task $(PSLC_TASK_ID)"; fi; \
		if [ -n "$(VERIFY_CMD)" ]; then FLAGS="$$FLAGS --verify-cmd '$(VERIFY_CMD)'"; fi; \
		ngpowers change post-deploy $$FLAGS; \
	fi
