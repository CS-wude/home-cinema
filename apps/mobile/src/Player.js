import React, { useEffect, useRef, useState } from "react";
import { View, Text, Button, AppState } from "react-native";
import { useVideoPlayer, VideoView } from "expo-video";
import * as Secure from "expo-secure-store";
import { localPath } from "./rules";
let sequence = Promise.resolve();
function nextSequence() {
  const value = sequence.then(async () => {
    const n = Math.max(
      Date.now(),
      Number(await Secure.getItemAsync("cinema.progress.sequence")) + 1,
    );
    await Secure.setItemAsync("cinema.progress.sequence", String(n));
    return n;
  });
  sequence = value.catch(() => {});
  return value;
}
export function Player(props) {
  return <ItemPlayer key={props.item.id} {...props} />;
}
function ItemPlayer({ api, item, files, offline, next }) {
  const player = useVideoPlayer(null),
    [error, E] = useState(""),
    [tracks, T] = useState([]),
    [choice, C] = useState({});
  const [versions, setVersions] = useState(null);
  const [showVersions, setShowVersions] = useState(false);
  const [selected, setSelected] = useState(null);
  useEffect(() => {
    if (offline) return;
    let alive = true;
    api
      .request("library/" + encodeURIComponent(item.id) + "/versions")
      .then((rows) => {
        if (alive && Array.isArray(rows))
          setVersions({ item: item.id, rows: rows.slice(0, 100) });
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [api, item.id, offline]);
  const sourceLoaded = useRef(false);
  const detachedPosition = useRef(undefined);
  function selectedPosition() {
    return sourceLoaded.current
      ? Math.max(0, Math.round(player.currentTime * 1e7))
      : (detachedPosition.current ?? choice.start_ticks);
  }
  useEffect(() => {
    sourceLoaded.current = false;
    detachedPosition.current = choice.start_ticks;
    let alive = true,
      session,
      expectedUri,
      loaded = false,
      pending = Promise.resolve(),
      last = null,
      terminal = false,
      token,
      retries = 0,
      replacing = false,
      resume = choice.start_ticks;
    E("");
    function unload() {
      if (sourceLoaded.current) {
        const position = Math.round(player.currentTime * 1e7);
        if (Number.isSafeInteger(position) && position >= 0) resume = position;
      }
      detachedPosition.current = resume;
      sourceLoaded.current = false;
      loaded = false;
      player.pause();
    }
    async function rebind() {
      unload();
      token = api.session.tokens.access_token;
      await player.replaceAsync({
        uri: expectedUri,
        contentType: session.mode === "hls" ? "hls" : "auto",
        headers: { Authorization: "Bearer " + token },
      });
    }
    function report(finished = false) {
      if (
        !alive ||
        !session ||
        !loaded ||
        terminal ||
        !Number.isFinite(player.duration) ||
        player.duration <= 0
      )
        return;
      const duration = Math.round(player.duration * 1e7);
      const position = Math.min(
        duration,
        Math.max(0, Math.round(player.currentTime * 1e7)),
      );
      if (!Number.isSafeInteger(position)) return;
      if (position === last && !finished) return;
      last = position;
      terminal = finished;
      pending = pending
        .then(async () => {
          await api.request("progress", "POST", {
            session_id: session.id,
            item_id: item.id,
            device_id: api.session.device,
            position_ticks: position,
            duration_ticks: duration,
            finished,
            sequence: await nextSequence(),
          });
          if (
            alive &&
            !finished &&
            !replacing &&
            token !== api.session.tokens.access_token
          ) {
            replacing = true;
            try {
              await rebind();
            } finally {
              replacing = false;
            }
          }
        })
        .catch((e) => {
          if (alive) {
            E(e.message);
            if ([401, 403].includes(e.status)) {
              expectedUri = null;
              unload();
              void player.replaceAsync(null).catch(() => {});
            }
          }
        });
    }
    const listeners = [
      player.addListener("sourceLoad", (event) => {
        if (
          !alive ||
          loaded ||
          !expectedUri ||
          event.videoSource?.uri !== expectedUri
        )
          return;
        loaded = true;
        sourceLoaded.current = true;
        player.currentTime = (resume ?? session?.position_ticks ?? 0) / 1e7;
        player.play();
      }),
      player.addListener("timeUpdate", () => report()),
      player.addListener("playToEnd", () => report(true)),
      player.addListener("statusChange", (s) => {
        if (!alive || !s.error) return;
        E(s.error.message);
        if (!offline && session && !replacing && retries < 1) {
          retries++;
          replacing = true;
          unload();
          api
            .rotate(token)
            .then(async () => {
              if (!alive) return;
              await rebind();
            })
            .catch(async (e) => {
              if (alive) {
                E(e.message);
                expectedUri = null;
                unload();
                await player.replaceAsync(null);
              }
            })
            .finally(() => {
              replacing = false;
            });
        }
      }),
      AppState.addEventListener("change", (state) => {
        if (state !== "active") {
          player.pause();
          report();
        }
      }),
    ];
    const timer =
      offline &&
      setInterval(() => {
        try {
          files.playable(offline);
        } catch (e) {
          unload();
          clearInterval(timer);
          expectedUri = null;
          void player.replaceAsync(null).catch(() => {});
          E(e.message);
        }
      }, 1000);
    player.timeUpdateEventInterval = 5;
    (async () => {
      if (offline) {
        expectedUri = files.playable(offline);
        await player.replaceAsync({ uri: expectedUri });
        return;
      }
      if (resume === undefined) {
        const records = await api.request("me/progress");
        resume =
          records.find((r) => r.item_id === item.id && !r.finished)
            ?.position_ticks ?? 0;
        if (!alive) return;
      }
      session = await api.request("playback/sessions", "POST", {
        item_id: item.id,
        device_id: api.session.device,
        ...choice,
        start_ticks: resume,
      });
      if (!alive) {
        await api.request("playback/sessions/" + session.id, "DELETE");
        return;
      }
      setSelected(session.media_source_id);
      T(session.tracks);
      expectedUri = localPath(api.session.server, session.manifest_path);
      token = api.session.tokens.access_token;
      await player.replaceAsync({
        uri: expectedUri,
        contentType: session.mode === "hls" ? "hls" : "auto",
        headers: { Authorization: "Bearer " + token },
      });
    })().catch((e) => {
      if (alive) E(e.message);
    });
    return () => {
      try {
        report();
        player.pause();
      } catch {
        /* Native handle can already be released on unmount. */
      }
      alive = false;
      listeners.forEach((s) => s.remove());
      if (timer) clearInterval(timer);
      if (session)
        pending.finally(() =>
          api
            .request("playback/sessions/" + session.id, "DELETE")
            .catch(() => {}),
        );
    };
  }, [player, api, item.id, choice, offline, files]);
  return (
    <View>
      <VideoView
        player={player}
        nativeControls
        fullscreenOptions={{ enable: true }}
        style={{ width: "100%", aspectRatio: 16 / 9 }}
      />
      <Text>{error}</Text>
      {!offline && versions?.item === item.id && versions.rows.length > 1 && (
        <Button
          title="选择版本"
          accessibilityState={{ expanded: showVersions }}
          onPress={() => setShowVersions((value) => !value)}
        />
      )}
      {showVersions &&
        !offline &&
        versions?.item === item.id &&
        versions.rows.length > 1 &&
        versions.rows.map((v, i) => (
          <Button
            key={v.id}
            title={v.name || `版本 ${i + 1}`}
            disabled={v.id === selected}
            onPress={() => {
              setShowVersions(false);
              T([]);
              C({ media_source_id: v.id, start_ticks: selectedPosition() });
            }}
          />
        ))}
      {tracks.map((t) => (
        <Button
          key={t.type + t.index}
          title={t.title || t.language || t.type + " " + t.index}
          onPress={() =>
            C({
              ...choice,
              media_source_id: choice.media_source_id ?? selected,
              [t.type + "_index"]: t.index,
              start_ticks: selectedPosition(),
            })
          }
        />
      ))}
      <Button
        title="重新载入"
        onPress={() =>
          C({
            ...choice,
            start_ticks: selectedPosition(),
          })
        }
      />
      {next && <Button title="下一集" onPress={next} />}
    </View>
  );
}
