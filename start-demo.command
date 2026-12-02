#!/bin/bash
# Starts the VM Dashboard with DEMO DATA (a simulated fleet of 10 VMs), no clusters needed (macOS and Linux).
# On a Mac, double-click this file in Finder.
exec "$(dirname "$0")/start.command" --demo "$@"
