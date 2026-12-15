package main

import (
	"os"

	"github.com/kaptanoguz/Lumbuz/tools/arsiv"
)

func main() {
	os.Exit(arsiv.Main(os.Args[1:]))
}
