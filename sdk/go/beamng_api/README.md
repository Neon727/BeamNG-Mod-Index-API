# BeamNG Mod Index Go SDK

A small Go client for the [BeamNG Mod Index API](https://beamng-api.neondoesstuff.com).

## Install

```sh
go get github.com/Neon727/BeamNG-Mod-Index-API/sdk/go/beamng_api
```

## Usage

```go
package main

import (
    "context"
    "fmt"
    "log"

    "github.com/Neon727/BeamNG-Mod-Index-API/sdk/go/beamng_api"
)

func main() {
    ctx := context.Background()
    client := beamng_api.New() // Or NewWithKey("your-api-key") for authenticated use.

    mods, err := client.GetMods(ctx, beamng_api.ModQuery{Sort: "downloads"})
    if err != nil {
        log.Fatal(err)
    }
    for _, mod := range mods.Data {
        fmt.Println(mod.Title, mod.Downloads)
    }
}
```

`GetAllMods` requires a key: create one at the API's `/keys` endpoint, then use
`beamng_api.NewWithKey(key)`. The SDK exposes API response errors as `*APIError`,
including the HTTP status code and response body.
