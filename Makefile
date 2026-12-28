.PHONY: help dev dev-down test test-full build deploy status logs backup rollback tunnel-setup tunnel-status tunnel-logs tunnel-restart tunnel-test tunnel-writes-enable tunnel-writes-disable vikunja-token-setup
help:
	@printf '%s\n' 'dev / dev-down   Start / stop the isolated hot-reload stack' 'test / test-full Run fast checks / disposable live integration' 'build            Build production images locally' 'deploy           Test, build, verify and deploy a release'  'status           Show production status' 'logs             Follow logs (SERVICE=planner)' 'backup           Back up production and download it securely' 'rollback         Restore the previous compatible release' 'tunnel-setup     Configure restricted credentials interactively' 'tunnel-status    Show tunnel service status' 'tunnel-logs      Follow tunnel service logs' 'tunnel-restart   Restart tunnel service' 'tunnel-test      Check readiness and run doctor'
	@printf '%s\n' 'tunnel-writes-enable / tunnel-writes-disable  Enable / revoke scoped ChatGPT writes'
	@printf '%s\n' 'vikunja-token-setup  Verify and install a replacement Vikunja token privately'
dev:
	python3 scripts/dev.py
dev-down:
	python3 scripts/dev.py down
test:
	python3 scripts/check.py
test-full: test
	.venv/bin/python -u scripts/validate-live.py
	.venv/bin/python -u tests/release_live.py
build:
	python3 scripts/workflow.py build
deploy:
	MP_STATE_CHANGE=$(STATE_CHANGE) python3 scripts/workflow.py deploy
status:
	python3 scripts/workflow.py status
logs:
	python3 scripts/workflow.py logs $(SERVICE)
backup:
	python3 scripts/workflow.py backup
rollback:
	python3 scripts/workflow.py rollback

tunnel-setup:
	python3 scripts/tunnel-setup.py
tunnel-status:
	python3 scripts/tunnel-manage.py status
tunnel-logs:
	python3 scripts/tunnel-manage.py logs
tunnel-restart:
	python3 scripts/tunnel-manage.py restart
tunnel-test:
	python3 scripts/tunnel-manage.py test
tunnel-writes-enable:
	python3 scripts/tunnel-write-control.py enable
tunnel-writes-disable:
	python3 scripts/tunnel-write-control.py disable
vikunja-token-setup:
	python3 scripts/vikunja-token-setup.py
