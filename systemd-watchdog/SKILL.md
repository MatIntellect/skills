# systemd-watchdog

## Когда использовать
- Плановая проверка здоровья всех агентов
- После перезагрузки VPS — убедиться что все поднялись
- При подозрении что бот упал или завис

[…]

## Как запустить

```bash
for svc in $(systemctl list-units --type=service | grep mat-channels@ | awk '{print $1}'); do
  STATUS=$(systemctl is-active "$svc")
  MEM=$(systemctl show "$svc" --property=MemoryCurrent --value 2>/dev/null)
  RESTARTS=$(systemctl show "$svc" --property=NRestarts --value 2>/dev/null)
  UPTIME=$(systemctl show "$svc" --property=ActiveEnterTimestamp --value)
  echo "$svc | status=$STATUS | mem=$MEM | restarts=$RESTARTS | since=$UPTIME"
done
```

[…]

## Примечания
- MemoryCurrent может быть [not set] если cgroup не настроен
