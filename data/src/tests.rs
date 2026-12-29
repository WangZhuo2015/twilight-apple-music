use super::*;
fn db() -> Engine {
    Engine::new(":memory:", "test", &Value::Null).unwrap()
}
fn live(prefix: u32) -> Value {
    let rows: Vec<_> = (0..3)
        .map(|i| {
            json!({"type":"songs","title":"Same","subtitle":"Artist",
        "identity":digest(&format!("library-songs/{i}")),"ref":format!("{:024x}",prefix+i),
        "duration":180,"available":i!=1,"hasCover":true})
        })
        .collect();
    json!({"code":"ok","region":"us","signed":true,"more":12,"rows":rows})
}
fn offline(_: Value) -> Result<Value> {
    panic!("unexpected player request")
}
#[test]
fn hit_rebinds_fresh_refs_only() {
    let mut d = db();
    let q = json!({"kind":"songs"});
    let first = d.list(&q, &mut |_| Ok(live(200))).unwrap();
    assert_eq!(first["origin"], "player");
    let stored = d.cache.get(&digest(&q.to_string())).unwrap();
    assert!(stored["rows"][0]["ref"].is_null());
    let warm = d.list(&q, &mut offline).unwrap();
    assert_eq!(warm["origin"], "cache");
    let one = &warm["rows"][0];
    assert_eq!(one["ref"], "2:0");
    assert!(one["identity"].is_null());
    let play = d
        .select(&one["ref"], &mut |req| {
            assert_eq!(req, q);
            Ok(live(600))
        })
        .unwrap();
    assert_eq!(
        play["command"],
        json!({"kind":"play","ref":format!("{:024x}",600),
        "following":[format!("{:024x}",602)],"source":{"kind":"songs","offset":12}})
    );
    assert_eq!(d.select(&json!("2:1"), &mut offline), Err("unavailable"));
    d.select(&json!("2:0"), &mut offline).unwrap();
}
#[test]
fn equal_titles_do_not_authorize_changed_tracks() {
    for mode in 0..4 {
        let mut d = db();
        let q = json!({"kind":"songs"});
        d.list(&q, &mut |_| Ok(live(1))).unwrap();
        d.list(&q, &mut offline).unwrap();
        let mut r = live(3);
        match mode {
            0 => r["rows"].as_array_mut().unwrap().swap(0, 2),
            1 => r["region"] = json!("jp"),
            2 => r["rows"][0]["duration"] = json!(181),
            _ => r["rows"][0]["available"] = json!(false),
        }
        assert_eq!(
            d.select(&json!("2:0"), &mut |_| Ok(r.clone())),
            Err("missing")
        );
        assert!(d.pages.is_empty());
        assert!(d.cache.get(&digest(&q.to_string())).is_none());
    }
}
#[test]
fn nested_selection_rebinds_parent_then_children() {
    let mut d = db();
    let albums = json!({"kind":"albums"});
    let parent = |n| {
        let mut a = live(n);
        a["rows"][0]["type"] = json!("albums");
        a
    };
    d.list(&albums, &mut |_| Ok(parent(1))).unwrap();
    d.list(&json!({"kind":"children","ref":"1:0"}), &mut |_| {
        Ok(live(9))
    })
    .unwrap();
    d.list(&albums, &mut offline).unwrap();
    d.list(&json!({"kind":"children","ref":"3:0"}), &mut offline)
        .unwrap();
    d.run(json!({"op":"keep","pages":[4]}), &mut offline)
        .unwrap();
    assert_eq!(d.pages.len(), 2);
    let play = d
        .select(&json!("4:0"), &mut |r| {
            if r == albums {
                return Ok(parent(100));
            }
            assert_eq!(r["ref"], format!("{:024x}", 100));
            Ok(live(500))
        })
        .unwrap();
    assert_eq!(play["command"]["source"]["ref"], format!("{:024x}", 100));
}
#[test]
fn search_refresh_guest_and_expiration() {
    let mut d = db();
    for _ in 0..2 {
        let r = d
            .list(&json!({"kind":"mine","term":"test"}), &mut |_| Ok(live(1)))
            .unwrap();
        assert_eq!(r["origin"], "player");
    }
    let q = json!({"kind":"songs"});
    d.list(&q, &mut |_| Ok(live(1))).unwrap();
    let refresh = json!({"kind":"songs","refresh":true});
    d.list(&refresh, &mut |rq| {
        assert_eq!(rq, refresh);
        Ok(live(2))
    })
    .unwrap();
    let mut guest = live(1);
    guest["signed"] = json!(false);
    assert_eq!(d.list(&refresh, &mut |_| Ok(guest.clone())), Err("login"));
    assert!(d.pages.is_empty());
    d.list(&q, &mut |_| Ok(guest.clone())).unwrap();
    assert_eq!(
        d.list(&q, &mut |_| Ok(live(1))).unwrap()["origin"],
        "player"
    );
    d.cache.put("expired", &live(100), -1).unwrap();
    assert!(d.cache.get("expired").is_none());
}
#[test]
fn stale_artwork_cannot_attach_to_new_page() {
    let mut d = db();
    let q = json!({"kind":"songs"});
    d.list(&q, &mut |_| Ok(live(1))).unwrap();
    let mut query = json!({"op":"thumbs","refs":["1:0"]});
    let web = d.run(query.clone(), &mut offline).unwrap();
    assert_eq!(web["web"][0], format!("{:024x}", 1));
    d.clear();
    d.list(&q, &mut |_| Ok(live(2))).unwrap();
    query["covers"] = json!({format!("{:024x}",1):"data:image/jpeg;base64,/9j/"});
    assert_eq!(d.run(query, &mut offline), Err("missing"));
}
#[test]
fn bad_inputs_stay_local() {
    let mut d = db();
    assert_eq!(
        d.list(&json!({"kind":"play"}), &mut offline),
        Err("unsupported")
    );
    assert_eq!(d.select(&json!("0:12"), &mut offline), Err("missing"));
    assert_eq!(
        d.list(&json!({"kind":"songs","offset":1000001}), &mut offline),
        Err("unsupported")
    );
    assert!(receive(&mut std::io::Cursor::new(vec![b' '; 524289])).is_err());
    assert!(
        Engine::new(
            ":memory:",
            "",
            &json!({"storefront":"us","developerToken":"a\nb"})
        )
        .is_err()
    );
}
